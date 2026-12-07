"""Launch an EC2 instance into an existing VPC + subnet, or remove it again, using argparse and boto3.

    python ec2_manager.py launch    --name web1 --vpc-id vpc-0abc... --subnet-id subnet-0def...
    python ec2_manager.py launch    --name web1 --vpc-id ... --subnet-id ... --custom-ssh-ip 203.0.113.7
    python ec2_manager.py launch    --name web1 --vpc-id ... --subnet-id ... --dry-run
    python ec2_manager.py terminate --name web1

launch:
  1. checks the VPC and subnet IDs (format first, then with describe_vpcs / describe_subnets) and
     that the subnet belongs to the VPC; warns if the subnet has no route to an Internet Gateway
  2. finds the newest official Amazon Linux 2023 AMI (owner "amazon") with describe_images
  3. finds your external IP (checkip.amazonaws.com) unless --custom-ssh-ip is given
  4. creates a key pair and saves the private key as <name>-key.pem with permissions 0400
  5. creates a security group that allows only SSH (22/tcp) from that IP
  6. launches the instance with a public IP and waits until it is running
  7. opens a TCP connection to port 22 with the socket module until sshd answers

If a step fails, everything created before it is removed again (key pair, .pem, security group,
instance). Every resource is tagged ManagedBy=ec2_manager, so terminate only deletes what this
script created.

"Amazon Linux 3" is the third generation of Amazon Linux, officially called Amazon Linux 2023.
"""

import argparse
import ipaddress
import logging
import os
import re
import shlex
import socket
import sys
import time
from pathlib import Path

import requests
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, WaiterError

# vpc_manager puts src/ on sys.path, so s3_manager can be imported after it.
from vpc_manager import RETRY_CONFIG, positive_int, vpc_filter

from s3_manager.client import init_client

logger = logging.getLogger("ec2_manager")

MANAGED_BY_KEY = "ManagedBy"
MANAGED_BY_VALUE = "ec2_manager"

SSH_PORT = 22
SSH_USER = "ec2-user"  # default user of Amazon Linux AMIs
DEFAULT_SSH_TIMEOUT = 180

# Official Amazon Linux 2023 images, e.g. al2023-ami-2023.6.20241121.0-kernel-6.1-x86_64.
# The "minimal" variant (al2023-ami-minimal-...) has no SSM agent and fewer packages.
AMI_OWNER = "amazon"
AMI_NAME_PATTERN = "al2023-ami-2023.*-kernel-*-{arch}"
ARCHITECTURES = ("x86_64", "arm64")
DEFAULT_INSTANCE_TYPES = {"x86_64": "t3.micro", "arm64": "t4g.micro"}

# Services that answer with nothing but the caller's public IP address.
IP_SERVICES = ("https://checkip.amazonaws.com", "https://api.ipify.org")

NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,62}$")
ID_LABELS = {"vpc": "VPC", "subnet": "subnet"}


# --------------------------------------------------------------------------- argparse types


def aws_id(prefix):
    """argparse type factory: an AWS resource ID like vpc-0123456789abcdef0.

    AWS IDs are the prefix, a dash and 8 (old) or 17 (current) hex characters. Checking the format
    first means a typo is reported before any request is sent to AWS.
    """
    pattern = re.compile(rf"^{prefix}-(?:[0-9a-f]{{8}}|[0-9a-f]{{17}})$")
    label = ID_LABELS.get(prefix, prefix)

    def parse(text):
        value = text.strip().lower()
        if not pattern.match(value):
            raise argparse.ArgumentTypeError(
                f"'{text}' is not a {label} ID like {prefix}-0123456789abcdef0"
            )
        return value

    parse.__name__ = f"{prefix}_id"
    return parse


def ssh_cidr(text):
    """argparse type for --custom-ssh-ip: an IPv4 address (made /32) or an IPv4 CIDR block."""
    try:
        network = ipaddress.ip_network(text.strip(), strict=True)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"'{text}' is not an IPv4 address or CIDR block like 203.0.113.7 or 203.0.113.0/24"
        ) from None
    if network.version != 4:
        raise argparse.ArgumentTypeError(f"'{text}' must be IPv4 (security group rule uses CidrIp)")
    return str(network)


def resource_name(text):
    """argparse type for --name: used in the key pair, .pem file and security group names."""
    if not NAME_PATTERN.match(text):
        raise argparse.ArgumentTypeError(
            f"'{text}' must be 1-63 letters, digits, '-' or '_', starting with a letter or digit"
        )
    return text


# --------------------------------------------------------------------------- naming / tags


def key_name(name):
    return f"{name}-key"


def security_group_name(name):
    return f"{name}-ssh-sg"


def key_file_path(key_dir, name):
    return Path(key_dir) / f"{key_name(name)}.pem"


def tag_spec(resource_type, name):
    """TagSpecifications for a create_* call: Name and ManagedBy=ec2_manager."""
    tags = [{"Key": "Name", "Value": name}, {"Key": MANAGED_BY_KEY, "Value": MANAGED_BY_VALUE}]
    return [{"ResourceType": resource_type, "Tags": tags}]


MANAGED_FILTER = {"Name": f"tag:{MANAGED_BY_KEY}", "Values": [MANAGED_BY_VALUE]}


# --------------------------------------------------------------------------- validation


def validate_vpc(ec2, vpc_id):
    """Return the VPC, or raise. A wrong ID raises ClientError InvalidVpcID.NotFound."""
    vpcs = ec2.describe_vpcs(VpcIds=[vpc_id]).get("Vpcs", [])
    if not vpcs:
        raise LookupError(f"VPC '{vpc_id}' was not found")
    vpc = vpcs[0]
    if vpc.get("State", "available") != "available":
        raise RuntimeError(f"VPC '{vpc_id}' is '{vpc['State']}', not 'available' yet")
    logger.info("VPC %s found (%s)", vpc_id, vpc.get("CidrBlock", "-"))
    return vpc


def validate_subnet(ec2, subnet_id, vpc_id):
    """Return the subnet if it exists, belongs to the VPC and has a free IP address."""
    subnets = ec2.describe_subnets(SubnetIds=[subnet_id]).get("Subnets", [])
    if not subnets:
        raise LookupError(f"Subnet '{subnet_id}' was not found")
    subnet = subnets[0]
    if subnet["VpcId"] != vpc_id:
        raise ValueError(
            f"Subnet '{subnet_id}' belongs to VPC {subnet['VpcId']}, not to {vpc_id}"
        )
    if subnet.get("State", "available") != "available":
        raise RuntimeError(f"Subnet '{subnet_id}' is '{subnet['State']}', not 'available' yet")
    if subnet.get("AvailableIpAddressCount", 1) == 0:
        raise RuntimeError(f"Subnet '{subnet_id}' has no free IP address left")
    logger.info(
        "Subnet %s found (%s, %s)",
        subnet_id, subnet.get("CidrBlock", "-"), subnet.get("AvailabilityZone", "-"),
    )
    return subnet


def find_route_table(ec2, subnet_id, vpc_id):
    """The route table the subnet uses: its own association, otherwise the VPC's main table."""
    tables = ec2.describe_route_tables(
        Filters=[{"Name": "association.subnet-id", "Values": [subnet_id]}]
    ).get("RouteTables", [])
    if tables:
        return tables[0]
    tables = ec2.describe_route_tables(
        Filters=vpc_filter(vpc_id) + [{"Name": "association.main", "Values": ["true"]}]
    ).get("RouteTables", [])
    return tables[0] if tables else None


def internet_gateway_route(ec2, subnet_id, vpc_id):
    """Return the Internet Gateway ID of the subnet's 0.0.0.0/0 route, or None (private subnet).

    Only a public subnet (default route to an Internet Gateway) can be reached from the internet,
    so without it the port 22 check can never succeed.
    """
    table = find_route_table(ec2, subnet_id, vpc_id)
    for route in (table or {}).get("Routes", []):
        gateway = route.get("GatewayId", "")
        if (
            route.get("DestinationCidrBlock") == "0.0.0.0/0"
            and gateway.startswith("igw-")
            and route.get("State", "active") == "active"
        ):
            return gateway
    return None


# --------------------------------------------------------------------------- AMI + IP


def find_latest_al2023_ami(ec2, arch="x86_64"):
    """Return the newest official Amazon Linux 2023 image (dict from describe_images).

    Owners=["amazon"] limits the search to images published by AWS itself, so a look-alike image
    from another account can't be picked. The newest one is the one with the latest CreationDate
    (ISO 8601 strings sort correctly as text).
    """
    images = ec2.describe_images(
        Owners=[AMI_OWNER],
        Filters=[
            {"Name": "name", "Values": [AMI_NAME_PATTERN.format(arch=arch)]},
            {"Name": "architecture", "Values": [arch]},
            {"Name": "state", "Values": ["available"]},
            {"Name": "root-device-type", "Values": ["ebs"]},
            {"Name": "virtualization-type", "Values": ["hvm"]},
        ],
    ).get("Images", [])
    images = [image for image in images if "minimal" not in image.get("Name", "")]
    if not images:
        raise LookupError(f"No official Amazon Linux 2023 AMI found for {arch} in this region")
    latest = max(images, key=lambda image: image["CreationDate"])
    logger.info("Latest Amazon Linux 2023 AMI: %s (%s)", latest["ImageId"], latest.get("Name"))
    return latest


def get_external_ip(timeout=5):
    """Return this computer's public IPv4 address, as the internet (and AWS) sees it."""
    errors = []
    for url in IP_SERVICES:
        try:
            response = requests.get(url, timeout=timeout)
            response.raise_for_status()
            address = str(ipaddress.IPv4Address(response.text.strip()))
            logger.info("Your external IP address is %s (from %s)", address, url)
            return address
        except (requests.RequestException, ValueError) as error:
            logger.debug("IP lookup with %s failed: %s", url, error)
            errors.append(f"{url}: {error}")
    raise RuntimeError(
        "Could not find your external IP address (" + "; ".join(errors) + "). "
        "Pass it with --custom-ssh-ip."
    )


# --------------------------------------------------------------------------- create


def save_private_key(path, material):
    """Write the private key so that only the owner can read it (0400), as ssh requires.

    os.open with O_EXCL never overwrites an existing file, and mode 0o600 means the key is never
    readable by others, not even for a moment. After writing, chmod makes it read-only (0400).
    """
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as key_file:
        key_file.write(material)
    os.chmod(path, 0o400)


def create_key_pair(ec2, name, key_dir):
    """Create an RSA key pair in AWS and save its private key as <key_dir>/<name>-key.pem.

    AWS returns the private key only once, in this response. Returns the path of the .pem file.
    """
    path = key_file_path(key_dir, name)
    if path.exists():
        raise FileExistsError(f"{path} already exists. Delete it or pick another --name.")

    response = ec2.create_key_pair(
        KeyName=key_name(name),
        KeyType="rsa",
        KeyFormat="pem",
        TagSpecifications=tag_spec("key-pair", key_name(name)),
    )
    try:
        save_private_key(path, response["KeyMaterial"])
    except OSError:
        ec2.delete_key_pair(KeyName=key_name(name))  # a key pair without its .pem is useless
        raise
    logger.info("Created key pair %s, private key saved to %s (0400)", key_name(name), path)
    return path


def create_ssh_security_group(ec2, name, vpc_id, cidr):
    """Create a security group in the VPC that allows only SSH (22/tcp) from cidr."""
    group_id = ec2.create_security_group(
        GroupName=security_group_name(name),
        Description=f"SSH to {name} from {cidr} (ec2_manager)",
        VpcId=vpc_id,
        TagSpecifications=tag_spec("security-group", security_group_name(name)),
    )["GroupId"]
    logger.info("Created security group %s (%s)", group_id, security_group_name(name))

    try:
        ec2.authorize_security_group_ingress(
            GroupId=group_id,
            IpPermissions=[
                {
                    "IpProtocol": "tcp",
                    "FromPort": SSH_PORT,
                    "ToPort": SSH_PORT,
                    "IpRanges": [{"CidrIp": cidr, "Description": "SSH (ec2_manager)"}],
                }
            ],
        )
    except ClientError:
        ec2.delete_security_group(GroupId=group_id)
        raise
    logger.info("Allowed 22/tcp from %s", cidr)
    return group_id


def launch_instance(ec2, name, ami_id, instance_type, subnet_id, group_id):
    """Start one instance in the subnet with a public IP, the key pair and the security group."""
    response = ec2.run_instances(
        ImageId=ami_id,
        InstanceType=instance_type,
        KeyName=key_name(name),
        MinCount=1,
        MaxCount=1,
        NetworkInterfaces=[
            {
                "DeviceIndex": 0,
                "SubnetId": subnet_id,
                "Groups": [group_id],
                "AssociatePublicIpAddress": True,
                "DeleteOnTermination": True,
            }
        ],
        MetadataOptions={"HttpTokens": "required"},  # IMDSv2 only
        TagSpecifications=tag_spec("instance", name) + tag_spec("volume", name),
    )
    instance_id = response["Instances"][0]["InstanceId"]
    logger.info("Launched instance %s (%s, %s)", instance_id, instance_type, ami_id)
    return instance_id


def wait_until_running(ec2, instance_id):
    """Wait until the instance state is 'running' and return its public IP address."""
    logger.info("Waiting until %s is running", instance_id)
    ec2.get_waiter("instance_running").wait(
        InstanceIds=[instance_id], WaiterConfig={"Delay": 5, "MaxAttempts": 60}
    )
    reservations = ec2.describe_instances(InstanceIds=[instance_id])["Reservations"]
    instance = reservations[0]["Instances"][0]
    public_ip = instance.get("PublicIpAddress")
    if not public_ip:
        raise RuntimeError(f"Instance {instance_id} is running but has no public IP address")
    logger.info("Instance %s is running, public IP %s", instance_id, public_ip)
    return public_ip


def wait_for_port(host, port=SSH_PORT, timeout=DEFAULT_SSH_TIMEOUT, interval=5, connect_timeout=5):
    """Try a TCP connection to host:port until it works; return the server's first line.

    "running" only means the virtual machine has started. sshd needs a few more seconds to boot,
    so the connection is retried every `interval` seconds until `timeout`. sshd greets every new
    connection with a line like "SSH-2.0-OpenSSH_8.7", which proves it is really SSH answering.
    """
    deadline = time.monotonic() + timeout
    attempt = 0
    last_error = None
    while True:
        attempt += 1
        try:
            with socket.create_connection((host, port), timeout=connect_timeout) as connection:
                try:
                    banner = connection.recv(256).decode(errors="replace").strip()
                except OSError:
                    banner = ""
                logger.debug("Connected to %s:%s on attempt %d", host, port, attempt)
                return banner or "connected (no banner)"
        except OSError as error:
            last_error = error
            logger.info("Port %s on %s not reachable yet (attempt %d: %s)", port, host, attempt, error)
        if time.monotonic() + interval > deadline:
            raise TimeoutError(
                f"Port {port} on {host} was not reachable within {timeout} seconds "
                f"(last error: {last_error})"
            )
        time.sleep(interval)


# --------------------------------------------------------------------------- delete


def terminate_and_wait(ec2, instance_ids):
    ec2.terminate_instances(InstanceIds=instance_ids)
    logger.info("Terminating %s, waiting until it is gone (about 1 minute)", ", ".join(instance_ids))
    ec2.get_waiter("instance_terminated").wait(
        InstanceIds=instance_ids, WaiterConfig={"Delay": 5, "MaxAttempts": 60}
    )


def delete_security_group(ec2, group_id, attempts=6, delay=10):
    """Delete the security group, retrying while the instance's network card is still detaching.

    Right after termination AWS can still answer DependencyViolation for a few seconds.
    """
    for attempt in range(1, attempts + 1):
        try:
            ec2.delete_security_group(GroupId=group_id)
            logger.info("Deleted security group %s", group_id)
            return
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            if code != "DependencyViolation" or attempt == attempts:
                raise
            logger.info("Security group %s still in use, retrying in %ds", group_id, delay)
            time.sleep(delay)


def remove_key_file(path):
    path = Path(path)
    if path.exists():
        path.unlink()  # needs write access to the folder, not to the read-only file
        logger.info("Removed %s", path)


def rollback(ec2, created):
    """Best effort: delete what a failed launch already created, newest first."""
    steps = []
    if created.get("instance_id"):
        steps.append(("instance", lambda: terminate_and_wait(ec2, [created["instance_id"]])))
    if created.get("security_group_id"):
        steps.append(("security group", lambda: delete_security_group(ec2, created["security_group_id"])))
    if created.get("key_name"):
        steps.append(("key pair", lambda: ec2.delete_key_pair(KeyName=created["key_name"])))
    if created.get("key_file"):
        steps.append(("key file", lambda: remove_key_file(created["key_file"])))

    for label, step in steps:
        try:
            step()
        except (ClientError, WaiterError, BotoCoreError, OSError) as error:
            logger.warning("Rollback: could not delete the %s: %s", label, error)


def find_instances(ec2, name):
    """IDs of instances this script launched with the Name tag that are not terminated yet."""
    response = ec2.describe_instances(
        Filters=[
            {"Name": "tag:Name", "Values": [name]},
            MANAGED_FILTER,
            {
                "Name": "instance-state-name",
                "Values": ["pending", "running", "stopping", "stopped", "shutting-down"],
            },
        ]
    )
    return [
        instance["InstanceId"]
        for reservation in response.get("Reservations", [])
        for instance in reservation.get("Instances", [])
    ]


def find_security_groups(ec2, name):
    response = ec2.describe_security_groups(
        Filters=[{"Name": "group-name", "Values": [security_group_name(name)]}, MANAGED_FILTER]
    )
    return [group["GroupId"] for group in response.get("SecurityGroups", [])]


def find_key_pairs(ec2, name):
    response = ec2.describe_key_pairs(
        Filters=[{"Name": "key-name", "Values": [key_name(name)]}, MANAGED_FILTER]
    )
    return [pair["KeyName"] for pair in response.get("KeyPairs", [])]


def terminate(ec2, name, key_dir):
    """Delete the instance, security group, key pair and .pem file of a launch.

    The order matters: a security group can't be deleted while an instance still uses it, so the
    instance goes first and the script waits until it is terminated. Returns the deleted IDs.
    Raises LookupError if nothing was found.
    """
    instance_ids = find_instances(ec2, name)
    group_ids = find_security_groups(ec2, name)
    key_names = find_key_pairs(ec2, name)
    if not (instance_ids or group_ids or key_names):
        raise LookupError(f"Nothing named '{name}' launched by ec2_manager was found")

    deleted = []
    if instance_ids:
        terminate_and_wait(ec2, instance_ids)
        deleted += instance_ids
    for group_id in group_ids:
        delete_security_group(ec2, group_id)
        deleted.append(group_id)
    for pair in key_names:
        ec2.delete_key_pair(KeyName=pair)
        logger.info("Deleted key pair %s", pair)
        deleted.append(pair)

    # Only remove the local .pem when its key pair was ours, never an unrelated file.
    path = key_file_path(key_dir, name)
    if key_names and path.exists():
        remove_key_file(path)
        deleted.append(str(path))
    return deleted


# --------------------------------------------------------------------------- launch


def prepare_launch(ec2, args):
    """Every check and lookup of a launch, without creating anything. Returns the plan dict."""
    key_dir = Path(args.key_dir)
    if not key_dir.is_dir():
        raise ValueError(f"--key-dir '{key_dir}' is not a folder")
    key_file = key_file_path(key_dir, args.name)
    if key_file.exists():
        raise FileExistsError(f"{key_file} already exists. Delete it or pick another --name.")

    vpc = validate_vpc(ec2, args.vpc_id)
    subnet = validate_subnet(ec2, args.subnet_id, args.vpc_id)
    if find_instances(ec2, args.name):
        raise RuntimeError(
            f"An instance named '{args.name}' launched by ec2_manager already exists. "
            f"Run: python ec2_manager.py terminate --name {args.name}"
        )
    igw = internet_gateway_route(ec2, args.subnet_id, args.vpc_id)
    if not igw:
        logger.warning(
            "Subnet %s has no route 0.0.0.0/0 -> Internet Gateway (private subnet): the instance "
            "will not be reachable from the internet and the port 22 check will fail",
            args.subnet_id,
        )

    ami = find_latest_al2023_ami(ec2, args.arch)
    cidr = args.custom_ssh_ip or f"{get_external_ip()}/32"
    if cidr == "0.0.0.0/0":
        logger.warning("SSH will be open to the whole internet (0.0.0.0/0)")

    return {
        "name": args.name,
        "vpc": vpc,
        "subnet": subnet,
        "internet_gateway": igw,
        "ami": ami,
        "instance_type": args.instance_type or DEFAULT_INSTANCE_TYPES[args.arch],
        "ssh_cidr": cidr,
        "key_file": key_file,
    }


def create_resources(ec2, plan):
    """Create key pair, security group and instance; on failure remove them again (rollback)."""
    created = {}
    try:
        created["key_file"] = create_key_pair(ec2, plan["name"], plan["key_file"].parent)
        created["key_name"] = key_name(plan["name"])
        created["security_group_id"] = create_ssh_security_group(
            ec2, plan["name"], plan["vpc"]["VpcId"], plan["ssh_cidr"]
        )
        created["instance_id"] = launch_instance(
            ec2, plan["name"], plan["ami"]["ImageId"], plan["instance_type"],
            plan["subnet"]["SubnetId"], created["security_group_id"],
        )
        created["public_ip"] = wait_until_running(ec2, created["instance_id"])
    except (Exception, KeyboardInterrupt):
        if created:
            logger.error("Launch failed, removing what was already created")
            rollback(ec2, created)
        raise
    return created


def ssh_command(key_file, public_ip):
    return f"ssh -i {shlex.quote(str(key_file))} {SSH_USER}@{public_ip}"


def subnet_text(plan):
    subnet = plan["subnet"]
    reach = f"public, 0.0.0.0/0 -> {plan['internet_gateway']}" if plan["internet_gateway"] else "private"
    return f"{subnet['SubnetId']} ({subnet.get('CidrBlock', '-')}, {subnet.get('AvailabilityZone', '-')}, {reach})"


def ami_text(ami):
    return f"{ami['ImageId']} ({ami.get('Name', '-')}, created {ami['CreationDate'][:10]})"


def print_plan(plan):
    print("Dry run - nothing was created. 'launch' would make:")
    print(f"  {'vpc':<16} {plan['vpc']['VpcId']} ({plan['vpc'].get('CidrBlock', '-')})")
    print(f"  {'subnet':<16} {subnet_text(plan)}")
    print(f"  {'ami':<16} {ami_text(plan['ami'])}")
    print(f"  {'instance_type':<16} {plan['instance_type']}")
    print(f"  {'key_pair':<16} {key_name(plan['name'])} -> {plan['key_file']} (0400)")
    print(f"  {'security_group':<16} {security_group_name(plan['name'])}: 22/tcp from {plan['ssh_cidr']}")


def print_launched(plan, created):
    print(f"Instance '{plan['name']}' launched:")
    print(f"  {'instance_id':<16} {created['instance_id']}")
    print(f"  {'ami':<16} {ami_text(plan['ami'])}")
    print(f"  {'instance_type':<16} {plan['instance_type']}")
    print(f"  {'subnet':<16} {subnet_text(plan)}")
    print(f"  {'public_ip':<16} {created['public_ip']}")
    print(f"  {'security_group':<16} {created['security_group_id']} (22/tcp from {plan['ssh_cidr']})")
    print(f"  {'key_file':<16} {created['key_file']} (0400)")


def run_launch(ec2, args):
    plan = prepare_launch(ec2, args)
    if args.dry_run:
        print_plan(plan)
        return 0

    created = create_resources(ec2, plan)
    print_launched(plan, created)

    print(f"Checking port {SSH_PORT} on {created['public_ip']} (up to {args.ssh_timeout}s) ...")
    command = ssh_command(created["key_file"], created["public_ip"])
    try:
        banner = wait_for_port(created["public_ip"], SSH_PORT, args.ssh_timeout)
    except TimeoutError as error:
        print(f"Error: {error}", file=sys.stderr)
        print(
            "The instance is running. Check that the subnet is public and that your IP did not "
            f"change, then try: {command}\n"
            f"Remove everything with: python ec2_manager.py terminate --name {args.name}",
            file=sys.stderr,
        )
        return 1

    print(f"Port {SSH_PORT} reachable: {banner}")
    print(f"Connect with: {command}")
    return 0


def run_terminate(ec2, args):
    deleted = terminate(ec2, args.name, args.key_dir)
    print(f"'{args.name}' terminated. Deleted {len(deleted)} resources:")
    for resource in deleted:
        print(f"  {resource}")
    return 0


# --------------------------------------------------------------------------- errors


PERMISSION_HELP = (
    "Permission denied",
    "Your IAM user/role is not allowed to do this. In AWS Academy only some actions, regions and "
    "instance types are allowed.",
)
ID_HELP = ("Invalid ID", "Check the ID and --region (python vpc_manager.py list shows your VPCs).")
DUPLICATE_HELP = (
    "Already exists",
    "Remove the old one with 'python ec2_manager.py terminate --name NAME' or pick another --name.",
)

ERROR_HELP = {
    "UnauthorizedOperation": PERMISSION_HELP,
    "AccessDenied": PERMISSION_HELP,
    "AccessDeniedException": PERMISSION_HELP,
    "AuthFailure": ("Invalid credentials", "Check AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY in .env."),
    "InvalidClientTokenId": ("Invalid credentials", "Check AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY in .env."),
    "ExpiredToken": (
        "Session expired",
        "AWS Academy credentials last a few hours: copy fresh ones (with AWS_SESSION_TOKEN) into .env.",
    ),
    "RequestExpired": ("Session expired", "Check your computer's clock and refresh the credentials in .env."),
    "InvalidVpcID.NotFound": ID_HELP,
    "InvalidVpcID.Malformed": ID_HELP,
    "InvalidSubnetID.NotFound": ID_HELP,
    "InvalidSubnetID.Malformed": ID_HELP,
    "InvalidAMIID.NotFound": ID_HELP,
    "InvalidKeyPair.Duplicate": DUPLICATE_HELP,
    "InvalidGroup.Duplicate": DUPLICATE_HELP,
    "InsufficientInstanceCapacity": (
        "No capacity",
        "AWS has no free capacity for this type in this zone; try another --instance-type or a "
        "subnet in another zone.",
    ),
    "Unsupported": (
        "Not supported",
        "This instance type is not offered in the subnet's zone; try another --instance-type or subnet.",
    ),
    "VcpuLimitExceeded": ("Quota reached", "Terminate other instances or ask AWS for a higher vCPU quota."),
    "InstanceLimitExceeded": ("Quota reached", "Terminate other instances or ask AWS for a higher quota."),
    "InvalidParameterValue": (
        "Invalid parameter",
        "Often an instance type that does not match --arch (t2/t3 = x86_64, t4g = arm64).",
    ),
    "InvalidParameterCombination": ("Invalid parameter", "Often an --instance-type that does not match --arch."),
}


def clean_message(message):
    """Drop the long encoded blob that UnauthorizedOperation messages end with."""
    return message.split(" Encoded authorization failure message:")[0].strip().rstrip(".")


def format_aws_error(error):
    """Turn a botocore ClientError into one readable line (+ a hint), e.g.

    Error [InvalidSubnetID.NotFound] Invalid ID: The subnet ID 'subnet-1' does not exist (DescribeSubnets)
      Hint: Check the ID and --region ...
    """
    details = error.response.get("Error", {})
    code = details.get("Code", "Unknown")
    message = clean_message(details.get("Message", str(error)))
    label, hint = ERROR_HELP.get(code, (None, None))
    if label is None and code.startswith("AccessDenied"):
        label, hint = PERMISSION_HELP

    text = f"Error [{code}] {label}: {message}" if label else f"Error [{code}]: {message}"
    if error.operation_name:
        text += f" ({error.operation_name})"
    if hint:
        text += f"\n  Hint: {hint}"
    return text


def describe_error(error):
    """One readable message for any error main() catches, instead of a Python traceback."""
    if isinstance(error, ClientError):
        return format_aws_error(error)
    if isinstance(error, WaiterError):  # a waiter gave up, e.g. the instance went to 'terminated'
        last = (error.last_response or {}).get("Error", {})
        reason = last.get("Message") or error.kwargs.get("reason") or error
        return f"Error: waiting for AWS failed ({error.kwargs.get('name')}): {reason}"
    if isinstance(error, NoCredentialsError):
        return "Error: no AWS credentials found. Put them in .env (see .env.example)."
    if isinstance(error, BotoCoreError):
        return f"Error: could not reach AWS: {error}"
    return f"Error: {error}"


# --------------------------------------------------------------------------- CLI


def build_parser():
    parser = argparse.ArgumentParser(
        prog="ec2_manager.py",
        description=(
            "Launch an Amazon Linux 2023 EC2 instance into an existing VPC and subnet, "
            "with SSH allowed only from your IP, or terminate it again."
        ),
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug logs")
    actions = parser.add_subparsers(dest="action", required=True, metavar="{launch,terminate}")

    launch = actions.add_parser(
        "launch",
        help="create key pair (.pem), SSH security group and instance, then check port 22",
        description=(
            "Validate the VPC and subnet, find the latest Amazon Linux 2023 AMI, create a key "
            "pair (.pem, 0400) and a security group for SSH from your IP, launch the instance, "
            "wait until it runs and check that port 22 answers."
        ),
    )
    launch.add_argument("--name", required=True, type=resource_name,
                        help="instance Name tag; also names <name>-key(.pem) and <name>-ssh-sg")
    launch.add_argument("--vpc-id", required=True, type=aws_id("vpc"), help="e.g. vpc-0123456789abcdef0")
    launch.add_argument("--subnet-id", required=True, type=aws_id("subnet"),
                        help="a public subnet of that VPC, e.g. subnet-0123456789abcdef0")
    launch.add_argument("--custom-ssh-ip", type=ssh_cidr, metavar="IP[/PREFIX]",
                        help="allow SSH from this IP/CIDR instead of your detected external IP")
    launch.add_argument("--arch", choices=ARCHITECTURES, default="x86_64",
                        help="CPU architecture of the AMI (default: x86_64)")
    launch.add_argument("--instance-type",
                        help="default: t3.micro (x86_64) or t4g.micro (arm64)")
    launch.add_argument("--key-dir", default=".", metavar="DIR",
                        help="folder for the .pem file (default: current folder)")
    launch.add_argument("--ssh-timeout", type=positive_int, default=DEFAULT_SSH_TIMEOUT, metavar="SECONDS",
                        help=f"how long to wait for port 22 (default: {DEFAULT_SSH_TIMEOUT})")
    launch.add_argument("--dry-run", action="store_true",
                        help="only validate and show what would be created")
    launch.add_argument("--region", help="AWS region (default: AWS_REGION or us-east-1)")

    remove = actions.add_parser(
        "terminate", help="terminate the instance and delete its security group, key pair and .pem"
    )
    remove.add_argument("--name", required=True, type=resource_name, help="the --name used for launch")
    remove.add_argument("--key-dir", default=".", metavar="DIR", help="folder of the .pem file")
    remove.add_argument("--region", help="AWS region (default: AWS_REGION or us-east-1)")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    for noisy in ("botocore", "boto3", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    try:
        ec2 = init_client(args.region, service="ec2", config=RETRY_CONFIG)
        if args.action == "launch":
            return run_launch(ec2, args)
        return run_terminate(ec2, args)
    except (ClientError, BotoCoreError, ValueError, LookupError, RuntimeError, OSError) as error:
        logger.debug("Full error", exc_info=True)  # traceback only with --verbose
        print(describe_error(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
