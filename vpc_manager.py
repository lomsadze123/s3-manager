"""Create, list or destroy a VPC with N public and M private subnets, using argparse and boto3.

    python vpc_manager.py create  --vpc-name my-vpc --public-subnets 3 --private-subnets 3
    python vpc_manager.py create  --vpc-name my-vpc --public-subnets 2 --private-subnets 4 --nat
    python vpc_manager.py create  --vpc-name my-vpc --public-subnets 3 --private-subnets 3 --dry-run
    python vpc_manager.py list    [--vpc-name my-vpc]
    python vpc_manager.py destroy --vpc-name my-vpc

create builds: a VPC (Name tag), an Internet Gateway attached to it, N public and M private
subnets (CIDR blocks calculated from the VPC CIDR, spread over the Availability Zones), one public
route table shared by all public subnets (0.0.0.0/0 -> Internet Gateway) and one private route
table shared by all private subnets (local only, or 0.0.0.0/0 -> NAT gateway with --nat).

Public vs private: a public subnet has a route to the Internet Gateway and gives new instances a
public IP, so they can be reached from the internet. A private subnet has no such route; its
instances can only talk inside the VPC, or go out (never in) through a NAT gateway.

AWS allows 200 subnets per VPC by default (more needs a quota increase from AWS Support), so
public + private is limited to 200. The default route table quota is also 200 per VPC, which is
why the subnets share two route tables instead of getting one each.

destroy finds everything by the VPC's Name tag and deletes it in the order AWS requires:
NAT gateway, its Elastic IP, Internet Gateway (detach, delete), subnets, route tables, VPC.
Any other order fails with DependencyViolation.

Every resource gets the tag ManagedBy=vpc_manager, so destroy never touches a VPC this script
did not create, even if it has the same name.
"""

import argparse
import ipaddress
import logging
import sys
from pathlib import Path

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, WaiterError

# Reuse the s3-manager client helper (.env credentials, AWS_SESSION_TOKEN for AWS Academy).
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from s3_manager.client import init_client  # noqa: E402

logger = logging.getLogger("vpc_manager")

MANAGED_BY_KEY = "ManagedBy"
MANAGED_BY_VALUE = "vpc_manager"
TIER_KEY = "Tier"

DEFAULT_VPC_CIDR = "10.0.0.0/16"
DEFAULT_SUBNET_PREFIX = 24

# AWS allows VPC and subnet CIDR blocks between /16 and /28.
MIN_PREFIX = 16
MAX_PREFIX = 28

# Default AWS quota: 200 subnets per VPC. More needs a request to AWS Support.
MAX_SUBNETS = 200

# Creating 200 subnets sends a few hundred requests in a row. The "standard" retry mode backs off
# and retries throttling errors (RequestLimitExceeded) instead of failing halfway.
RETRY_CONFIG = Config(retries={"mode": "standard", "max_attempts": 10})


# --------------------------------------------------------------------------- argparse types


def non_negative_int(text):
    """argparse type for subnet counts: a whole number, 0 or more."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a whole number") from None
    if value < 0:
        raise argparse.ArgumentTypeError(f"must be 0 or more, got {value}")
    return value


def positive_int(text):
    """argparse type for --az-count: a whole number, 1 or more."""
    value = non_negative_int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def prefix_length(text):
    """argparse type for --subnet-prefix: accepts '24' or '/24'."""
    try:
        return int(text.lstrip("/"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a prefix length like 24 or /24") from None


# --------------------------------------------------------------------------- subnet planning


def parse_cidr(cidr, label):
    """Turn a CIDR string into an IPv4Network, or raise ValueError with a readable message.

    strict=True rejects blocks with host bits set, e.g. 10.0.0.1/16 (should be 10.0.0.0/16).
    """
    try:
        network = ipaddress.ip_network(cidr, strict=True)
    except ValueError as error:
        raise ValueError(f"{label} CIDR '{cidr}' is not valid: {error}") from None

    if network.version != 4:
        raise ValueError(f"{label} CIDR '{cidr}' must be IPv4")
    if not MIN_PREFIX <= network.prefixlen <= MAX_PREFIX:
        raise ValueError(
            f"{label} CIDR '{cidr}' must have a prefix between /{MIN_PREFIX} and /{MAX_PREFIX} "
            f"(AWS limit), got /{network.prefixlen}"
        )
    return network


def plan_subnets(name, vpc_cidr, public_count, private_count, prefix=DEFAULT_SUBNET_PREFIX):
    """Work out the name and CIDR block of every subnet, before anything is created in AWS.

    The VPC is cut into blocks of size /prefix (vpc.subnets(new_prefix=prefix)) and the blocks are
    used in order: public subnets first, then private ones. Blocks never overlap and are always
    inside the VPC. Raises ValueError if the request is not possible.

    Returns a list of dicts: {"name", "cidr", "public", "index"} (index counts from 1 per kind).
    """
    vpc = parse_cidr(vpc_cidr, "VPC")
    if not vpc.is_private:
        logger.warning("VPC CIDR %s is not a private (RFC 1918) range", vpc)

    total = public_count + private_count
    if not 1 <= total <= MAX_SUBNETS:
        raise ValueError(
            f"public + private subnets must be between 1 and {MAX_SUBNETS} (AWS default limit per "
            f"VPC, more needs a quota increase from AWS Support), got {total}"
        )

    if not vpc.prefixlen <= prefix <= MAX_PREFIX:
        raise ValueError(
            f"Subnet prefix /{prefix} must be between /{vpc.prefixlen} (the VPC size) "
            f"and /{MAX_PREFIX} (AWS limit)"
        )

    capacity = 2 ** (prefix - vpc.prefixlen)
    if capacity < total:
        needed = vpc.prefixlen + (total - 1).bit_length()  # smallest prefix with enough blocks
        if needed <= MAX_PREFIX:
            hint = f" Use --subnet-prefix {needed} or a bigger --vpc-cidr."
        else:
            hint = " Use a bigger --vpc-cidr."
        raise ValueError(
            f"VPC {vpc} fits only {capacity} /{prefix} subnets, {total} requested.{hint}"
        )

    blocks = vpc.subnets(new_prefix=prefix)
    plan = []
    for kind, count in (("public", public_count), ("private", private_count)):
        for index in range(1, count + 1):
            plan.append(
                {
                    "name": f"{name}-{kind}-{index}",
                    "cidr": str(next(blocks)),
                    "public": kind == "public",
                    "index": index,
                }
            )
    return plan


def assign_zones(plan, zones):
    """Spread the subnets over the zones round-robin, separately for public and private.

    With zones [a, b]: public-1 -> a, public-2 -> b, public-3 -> a, and the same for private,
    so public-1 and private-1 are always in the same Availability Zone.
    """
    if not zones:
        raise ValueError("At least one Availability Zone is needed")
    return [{**subnet, "az": zones[(subnet["index"] - 1) % len(zones)]} for subnet in plan]


# --------------------------------------------------------------------------- helpers


def tag_spec(resource_type, name, **extra_tags):
    """TagSpecifications for a create_* call: Name, ManagedBy and any extra tags."""
    tags = [{"Key": "Name", "Value": name}, {"Key": MANAGED_BY_KEY, "Value": MANAGED_BY_VALUE}]
    tags += [{"Key": key, "Value": value} for key, value in extra_tags.items()]
    return [{"ResourceType": resource_type, "Tags": tags}]


def tag_of(resource, key):
    """Value of one tag of a described resource, or None."""
    return next((tag["Value"] for tag in resource.get("Tags", []) if tag["Key"] == key), None)


def find_vpcs(ec2, name):
    """Return the IDs of VPCs this script created with the given Name tag."""
    response = ec2.describe_vpcs(
        Filters=[
            {"Name": "tag:Name", "Values": [name]},
            {"Name": f"tag:{MANAGED_BY_KEY}", "Values": [MANAGED_BY_VALUE]},
        ]
    )
    return [vpc["VpcId"] for vpc in response.get("Vpcs", [])]


def get_availability_zones(ec2, count=None):
    """Return the available Availability Zones of the client's region (the first `count` ones)."""
    response = ec2.describe_availability_zones(
        Filters=[{"Name": "state", "Values": ["available"]}]
    )
    zones = [zone["ZoneName"] for zone in response.get("AvailabilityZones", [])]
    if not zones:
        raise RuntimeError("No available Availability Zone found in this region")
    if count is not None:
        if count > len(zones):
            raise RuntimeError(
                f"--az-count {count} is more than the {len(zones)} available zones: {', '.join(zones)}"
            )
        zones = zones[:count]
    return zones


# --------------------------------------------------------------------------- create


def create_vpc(ec2, name, cidr):
    """Create the VPC, wait until it is available and turn on DNS hostnames."""
    vpc_id = ec2.create_vpc(CidrBlock=cidr, TagSpecifications=tag_spec("vpc", name))["Vpc"]["VpcId"]
    logger.info("Created VPC %s (%s)", vpc_id, cidr)

    ec2.get_waiter("vpc_available").wait(VpcIds=[vpc_id])
    ec2.modify_vpc_attribute(VpcId=vpc_id, EnableDnsHostnames={"Value": True})
    return vpc_id


def create_internet_gateway(ec2, name, vpc_id):
    """Create an Internet Gateway and attach it to the VPC."""
    igw_id = ec2.create_internet_gateway(
        TagSpecifications=tag_spec("internet-gateway", f"{name}-igw")
    )["InternetGateway"]["InternetGatewayId"]
    logger.info("Created Internet Gateway %s", igw_id)

    ec2.attach_internet_gateway(InternetGatewayId=igw_id, VpcId=vpc_id)
    logger.info("Attached Internet Gateway %s to VPC %s", igw_id, vpc_id)
    return igw_id


def create_subnet(ec2, vpc_id, subnet):
    """Create one subnet from the plan (name, cidr, az, public) and return its ID."""
    tier = "public" if subnet["public"] else "private"
    subnet_id = ec2.create_subnet(
        VpcId=vpc_id,
        CidrBlock=subnet["cidr"],
        AvailabilityZone=subnet["az"],
        TagSpecifications=tag_spec("subnet", subnet["name"], **{TIER_KEY: tier}),
    )["Subnet"]["SubnetId"]
    logger.info("Created %s subnet %s (%s, %s)", tier, subnet_id, subnet["cidr"], subnet["az"])
    return subnet_id


def enable_auto_public_ips(ec2, subnet_id):
    """Give instances launched in this (public) subnet a public IP automatically."""
    ec2.modify_subnet_attribute(SubnetId=subnet_id, MapPublicIpOnLaunch={"Value": True})


def create_nat_gateway(ec2, name, public_subnet_id):
    """Allocate an Elastic IP and create a NAT gateway with it in a public subnet.

    A NAT gateway lets instances in private subnets reach the internet (updates, APIs), while
    nobody on the internet can start a connection to them. It must sit in a public subnet,
    because it sends the traffic on through the Internet Gateway. Returns (nat_id, allocation_id).
    """
    allocation_id = ec2.allocate_address(
        Domain="vpc", TagSpecifications=tag_spec("elastic-ip", f"{name}-nat-eip")
    )["AllocationId"]
    logger.info("Allocated Elastic IP %s", allocation_id)

    nat_id = ec2.create_nat_gateway(
        SubnetId=public_subnet_id,
        AllocationId=allocation_id,
        TagSpecifications=tag_spec("natgateway", f"{name}-nat"),
    )["NatGateway"]["NatGatewayId"]
    logger.info("Created NAT gateway %s, waiting until it is available (1-2 minutes)", nat_id)

    ec2.get_waiter("nat_gateway_available").wait(NatGatewayIds=[nat_id])
    return nat_id, allocation_id


def create_route_table(ec2, name, vpc_id, kind, igw_id=None, nat_id=None):
    """Create the route table for all subnets of one kind ("public" or "private").

    With igw_id (public) a default route 0.0.0.0/0 -> Internet Gateway is added.
    With nat_id (private + --nat) a default route 0.0.0.0/0 -> NAT gateway is added.
    Without both the table only has the automatic local route (traffic inside the VPC).
    """
    rt_id = ec2.create_route_table(
        VpcId=vpc_id, TagSpecifications=tag_spec("route-table", f"{name}-{kind}-rt")
    )["RouteTable"]["RouteTableId"]
    logger.info("Created %s route table %s", kind, rt_id)

    if igw_id:
        ec2.create_route(RouteTableId=rt_id, DestinationCidrBlock="0.0.0.0/0", GatewayId=igw_id)
        logger.info("Added route 0.0.0.0/0 -> %s to %s", igw_id, rt_id)
    elif nat_id:
        ec2.create_route(RouteTableId=rt_id, DestinationCidrBlock="0.0.0.0/0", NatGatewayId=nat_id)
        logger.info("Added route 0.0.0.0/0 -> %s to %s", nat_id, rt_id)
    return rt_id


def associate_route_table_to_subnet(ec2, rt_id, subnet_id):
    """Use this route table for the subnet (instead of the VPC's main route table)."""
    ec2.associate_route_table(RouteTableId=rt_id, SubnetId=subnet_id)
    logger.debug("Associated route table %s with subnet %s", rt_id, subnet_id)


def create_infrastructure(ec2, name, vpc_cidr, subnet_plan, nat=False):
    """Create the whole setup from a plan made by plan_subnets() + assign_zones().

    Returns a dict with every resource ID; "subnets" is the plan with an "id" added to each subnet.
    """
    public_plan = [subnet for subnet in subnet_plan if subnet["public"]]
    private_plan = [subnet for subnet in subnet_plan if not subnet["public"]]
    if nat and not (public_plan and private_plan):
        raise ValueError("--nat needs at least one public and one private subnet")

    if find_vpcs(ec2, name):
        raise RuntimeError(f"A VPC named '{name}' already exists. Destroy it first or pick another name.")

    vpc_id = create_vpc(ec2, name, vpc_cidr)
    resources = {"vpc": vpc_id, "internet_gateway": create_internet_gateway(ec2, name, vpc_id)}

    subnets = []
    for subnet in subnet_plan:
        subnet_id = create_subnet(ec2, vpc_id, subnet)
        if subnet["public"]:
            enable_auto_public_ips(ec2, subnet_id)
        subnets.append({**subnet, "id": subnet_id})
    resources["subnets"] = subnets

    nat_id = None
    if nat:
        first_public = next(subnet["id"] for subnet in subnets if subnet["public"])
        nat_id, resources["elastic_ip"] = create_nat_gateway(ec2, name, first_public)
        resources["nat_gateway"] = nat_id

    for kind, igw_id, gateway_nat in (
        ("public", resources["internet_gateway"], None),
        ("private", None, nat_id),
    ):
        members = [subnet["id"] for subnet in subnets if subnet["public"] == (kind == "public")]
        if not members:
            continue
        rt_id = create_route_table(ec2, name, vpc_id, kind, igw_id=igw_id, nat_id=gateway_nat)
        for subnet_id in members:
            associate_route_table_to_subnet(ec2, rt_id, subnet_id)
        resources[f"{kind}_route_table"] = rt_id
    return resources


# --------------------------------------------------------------------------- list


def subnet_sort_key(subnet):
    """Sort public subnets before private ones, then by CIDR block."""
    return (subnet["tier"] != "public", ipaddress.ip_network(subnet["cidr"]))


def list_vpcs(ec2, name=None):
    """Return the VPCs this script created (optionally only one name) with their subnets."""
    filters = [{"Name": f"tag:{MANAGED_BY_KEY}", "Values": [MANAGED_BY_VALUE]}]
    if name:
        filters.append({"Name": "tag:Name", "Values": [name]})

    vpcs = []
    for vpc in ec2.describe_vpcs(Filters=filters).get("Vpcs", []):
        subnets = []
        for subnet in ec2.describe_subnets(Filters=vpc_filter(vpc["VpcId"])).get("Subnets", []):
            tier = tag_of(subnet, TIER_KEY) or (
                "public" if subnet.get("MapPublicIpOnLaunch") else "private"
            )
            subnets.append(
                {
                    "id": subnet["SubnetId"],
                    "name": tag_of(subnet, "Name") or "-",
                    "cidr": subnet["CidrBlock"],
                    "az": subnet.get("AvailabilityZone", "-"),
                    "tier": tier,
                }
            )
        vpcs.append(
            {
                "id": vpc["VpcId"],
                "name": tag_of(vpc, "Name") or "-",
                "cidr": vpc.get("CidrBlock", "-"),
                "subnets": sorted(subnets, key=subnet_sort_key),
            }
        )
    return vpcs


# --------------------------------------------------------------------------- destroy


def vpc_filter(vpc_id):
    return [{"Name": "vpc-id", "Values": [vpc_id]}]


def delete_nat_gateways(ec2, vpc_id):
    """Step 1: delete the VPC's NAT gateways and wait until they are gone.

    Returns (deleted NAT IDs, allocation IDs of their Elastic IPs).
    """
    response = ec2.describe_nat_gateways(
        Filters=vpc_filter(vpc_id) + [{"Name": "state", "Values": ["pending", "available"]}]
    )
    nat_ids, allocation_ids = [], []
    for nat in response.get("NatGateways", []):
        nat_ids.append(nat["NatGatewayId"])
        allocation_ids += [
            address["AllocationId"]
            for address in nat.get("NatGatewayAddresses", [])
            if address.get("AllocationId")
        ]
        ec2.delete_nat_gateway(NatGatewayId=nat["NatGatewayId"])
        logger.info("Deleting NAT gateway %s", nat["NatGatewayId"])

    if nat_ids:
        logger.info("Waiting until the NAT gateway is deleted (about 1 minute)")
        ec2.get_waiter("nat_gateway_deleted").wait(NatGatewayIds=nat_ids)
    return nat_ids, allocation_ids


def release_elastic_ips(ec2, name, allocation_ids):
    """Step 2: release the NAT's Elastic IPs, plus any this script tagged for the name.

    The tag search also finds an Elastic IP left over when create failed before the NAT gateway
    was made. Elastic IPs that are not released keep costing money.
    """
    response = ec2.describe_addresses(
        Filters=[
            {"Name": "tag:Name", "Values": [f"{name}-nat-eip"]},
            {"Name": f"tag:{MANAGED_BY_KEY}", "Values": [MANAGED_BY_VALUE]},
        ]
    )
    tagged = [address["AllocationId"] for address in response.get("Addresses", [])]
    released = []
    for allocation_id in dict.fromkeys(allocation_ids + tagged):
        ec2.release_address(AllocationId=allocation_id)
        logger.info("Released Elastic IP %s", allocation_id)
        released.append(allocation_id)
    return released


def delete_internet_gateways(ec2, vpc_id):
    """Step 3 + 4: detach every Internet Gateway from the VPC, then delete it."""
    deleted = []
    response = ec2.describe_internet_gateways(
        Filters=[{"Name": "attachment.vpc-id", "Values": [vpc_id]}]
    )
    for igw in response.get("InternetGateways", []):
        igw_id = igw["InternetGatewayId"]
        ec2.detach_internet_gateway(InternetGatewayId=igw_id, VpcId=vpc_id)
        logger.info("Detached Internet Gateway %s from %s", igw_id, vpc_id)
        ec2.delete_internet_gateway(InternetGatewayId=igw_id)
        logger.info("Deleted Internet Gateway %s", igw_id)
        deleted.append(igw_id)
    return deleted


def delete_subnets(ec2, vpc_id):
    """Step 5a: delete every subnet (this also removes its route table association)."""
    deleted = []
    for subnet in ec2.describe_subnets(Filters=vpc_filter(vpc_id)).get("Subnets", []):
        ec2.delete_subnet(SubnetId=subnet["SubnetId"])
        logger.info("Deleted subnet %s", subnet["SubnetId"])
        deleted.append(subnet["SubnetId"])
    return deleted


def delete_route_tables(ec2, vpc_id):
    """Step 5b: delete every custom route table. The main one is deleted together with the VPC."""
    deleted = []
    for table in ec2.describe_route_tables(Filters=vpc_filter(vpc_id)).get("RouteTables", []):
        associations = table.get("Associations", [])
        if any(assoc.get("Main") for assoc in associations):
            continue
        for assoc in associations:
            ec2.disassociate_route_table(AssociationId=assoc["RouteTableAssociationId"])
        ec2.delete_route_table(RouteTableId=table["RouteTableId"])
        logger.info("Deleted route table %s", table["RouteTableId"])
        deleted.append(table["RouteTableId"])
    return deleted


def destroy_infrastructure(ec2, name):
    """Delete every VPC with this name (created by this script) and everything inside it.

    The NAT gateway and its Elastic IP go first: AWS refuses to detach the Internet Gateway while
    the VPC still has a mapped public address. Returns the list of deleted resource IDs.
    Raises LookupError if nothing was found.
    """
    vpc_ids = find_vpcs(ec2, name)
    if not vpc_ids:
        raise LookupError(f"No VPC named '{name}' created by vpc_manager was found")

    deleted = []
    for vpc_id in vpc_ids:
        nat_ids, allocation_ids = delete_nat_gateways(ec2, vpc_id)
        deleted += nat_ids
        deleted += release_elastic_ips(ec2, name, allocation_ids)
        deleted += delete_internet_gateways(ec2, vpc_id)
        deleted += delete_subnets(ec2, vpc_id)
        deleted += delete_route_tables(ec2, vpc_id)
        ec2.delete_vpc(VpcId=vpc_id)
        logger.info("Deleted VPC %s", vpc_id)
        deleted.append(vpc_id)
    return deleted


# --------------------------------------------------------------------------- output


def format_table(rows, columns):
    """Format a list of dicts as aligned text lines: a header and one line per row."""
    widths = [max([len(title)] + [len(str(row[key])) for row in rows]) for key, title in columns]
    lines = ["  " + "  ".join(title.ljust(width) for (_, title), width in zip(columns, widths))]
    for row in rows:
        lines.append(
            "  " + "  ".join(str(row[key]).ljust(width) for (key, _), width in zip(columns, widths))
        )
    return "\n".join(line.rstrip() for line in lines)


SUBNET_COLUMNS = [("name", "NAME"), ("cidr", "CIDR"), ("az", "AZ"), ("tier", "TIER")]


def subnet_rows(subnets):
    return [{**subnet, "tier": "public" if subnet["public"] else "private"} for subnet in subnets]


def count_kinds(subnets):
    public = sum(1 for subnet in subnets if subnet["public"])
    return public, len(subnets) - public


def print_plan(args, plan):
    """--dry-run output: what create would make, without calling any create API."""
    public, private = count_kinds(plan)
    private_route = "local + 0.0.0.0/0 -> NAT gateway" if args.nat else "local only"
    print("Dry run - nothing was created. 'create' would make:")
    print(f"  VPC {args.vpc_name} ({args.vpc_cidr}) + Internet Gateway {args.vpc_name}-igw")
    if args.nat:
        first_public = next(subnet["name"] for subnet in plan if subnet["public"])
        print(f"  NAT gateway {args.vpc_name}-nat + Elastic IP in {first_public}")
    if public:
        print(f"  route table {args.vpc_name}-public-rt:  local + 0.0.0.0/0 -> IGW ({public} subnets)")
    if private:
        print(f"  route table {args.vpc_name}-private-rt: {private_route} ({private} subnets)")
    print(f"Subnets ({public} public, {private} private):")
    print(format_table(subnet_rows(plan), SUBNET_COLUMNS))


def print_created(args, resources):
    public, private = count_kinds(resources["subnets"])
    print(f"VPC '{args.vpc_name}' created:")
    for key, value in resources.items():
        if key != "subnets":
            print(f"  {key:<20} {value}")
    print(f"Subnets ({public} public, {private} private):")
    print(format_table(subnet_rows(resources["subnets"]), SUBNET_COLUMNS + [("id", "ID")]))


# --------------------------------------------------------------------------- CLI


def build_parser():
    parser = argparse.ArgumentParser(
        prog="vpc_manager.py",
        description="Create, list or destroy a VPC with N public and M private subnets.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug logs")
    actions = parser.add_subparsers(dest="action", required=True, metavar="{create,list,destroy}")

    create = actions.add_parser(
        "create",
        help="create the VPC, IGW, subnets, route tables (and NAT gateway)",
        description=(
            f"Create a VPC with N public and M private subnets (together at most {MAX_SUBNETS}). "
            "Subnet CIDR blocks are calculated from --vpc-cidr and --subnet-prefix."
        ),
    )
    create.add_argument("--vpc-name", required=True, help="value of the VPC's Name tag")
    create.add_argument("--vpc-cidr", default=DEFAULT_VPC_CIDR, help=f"default: {DEFAULT_VPC_CIDR}")
    create.add_argument(
        "--public-subnets", type=non_negative_int, default=1, metavar="N",
        help="number of public subnets (route to the Internet Gateway, public IPs), default: 1",
    )
    create.add_argument(
        "--private-subnets", type=non_negative_int, default=1, metavar="M",
        help="number of private subnets (no route to the internet), default: 1",
    )
    create.add_argument(
        "--subnet-prefix", type=prefix_length, default=DEFAULT_SUBNET_PREFIX, metavar="PREFIX",
        help=f"size of every subnet, e.g. 24 = 256 addresses (default: {DEFAULT_SUBNET_PREFIX})",
    )
    zones = create.add_mutually_exclusive_group()
    zones.add_argument("--az", help="put every subnet in this Availability Zone, e.g. us-east-1a")
    zones.add_argument(
        "--az-count", type=positive_int, metavar="K",
        help="spread the subnets over the first K available zones (default: all of them)",
    )
    create.add_argument(
        "--nat", action="store_true",
        help="add a NAT gateway so private subnets can reach the internet (costs money per hour)",
    )
    create.add_argument(
        "--dry-run", action="store_true", help="only show what would be created"
    )
    create.add_argument("--region", help="AWS region (default: AWS_REGION or us-east-1)")

    listing = actions.add_parser("list", help="show the VPCs created by this script and their subnets")
    listing.add_argument("--vpc-name", help="only show the VPC with this Name tag")
    listing.add_argument("--region", help="AWS region (default: AWS_REGION or us-east-1)")

    destroy = actions.add_parser("destroy", help="delete everything created by 'create'")
    destroy.add_argument("--vpc-name", required=True, help="Name tag of the VPC to delete")
    destroy.add_argument("--region", help="AWS region (default: AWS_REGION or us-east-1)")
    return parser


def run_create(ec2, args, plan):
    try:
        zones = [args.az] if args.az else get_availability_zones(ec2, args.az_count)
    except RuntimeError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except ClientError as error:
        print(f"AWS error while reading the Availability Zones: {error}", file=sys.stderr)
        return 1

    plan = assign_zones(plan, zones)
    if args.dry_run:
        print_plan(args, plan)
        return 0

    try:
        resources = create_infrastructure(ec2, args.vpc_name, args.vpc_cidr, plan, nat=args.nat)
    except RuntimeError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except (ClientError, WaiterError) as error:
        print(f"AWS error while creating: {error}", file=sys.stderr)
        print(
            f"Some resources may already exist. Clean up with:\n"
            f"  python vpc_manager.py destroy --vpc-name {args.vpc_name}",
            file=sys.stderr,
        )
        return 1

    print_created(args, resources)
    return 0


def run_list(ec2, args):
    try:
        vpcs = list_vpcs(ec2, args.vpc_name)
    except ClientError as error:
        print(f"AWS error while listing: {error}", file=sys.stderr)
        return 1

    if not vpcs:
        which = f"named '{args.vpc_name}' " if args.vpc_name else ""
        print(f"No VPC {which}created by vpc_manager was found")
        return 0

    for vpc in vpcs:
        public = sum(1 for subnet in vpc["subnets"] if subnet["tier"] == "public")
        print(
            f"VPC {vpc['name']} ({vpc['id']}, {vpc['cidr']}): "
            f"{public} public, {len(vpc['subnets']) - public} private subnets"
        )
        if vpc["subnets"]:
            print(format_table(vpc["subnets"], SUBNET_COLUMNS + [("id", "ID")]))
    return 0


def run_destroy(ec2, args):
    try:
        deleted = destroy_infrastructure(ec2, args.vpc_name)
    except LookupError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") == "DependencyViolation":
            print(
                "Error: DependencyViolation - something else still uses this VPC "
                "(e.g. an EC2 instance, a load balancer or a network interface). "
                "Delete it and run destroy again.",
                file=sys.stderr,
            )
        else:
            print(f"AWS error while destroying: {error}", file=sys.stderr)
        return 1
    except WaiterError as error:
        print(f"Waiting for the NAT gateway to be deleted failed: {error}", file=sys.stderr)
        print("Run destroy again in a minute.", file=sys.stderr)
        return 1

    print(f"VPC '{args.vpc_name}' destroyed. Deleted {len(deleted)} resources:")
    for resource_id in deleted:
        print(f"  {resource_id}")
    return 0


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )

    plan = None
    if args.action == "create":
        # Every check runs before the first AWS call, so a bad request creates nothing.
        if args.nat and not (args.public_subnets and args.private_subnets):
            parser.error(
                "--nat needs at least one public subnet (for the NAT gateway) "
                "and one private subnet (to use it)"
            )
        try:
            plan = plan_subnets(
                args.vpc_name, args.vpc_cidr, args.public_subnets, args.private_subnets,
                args.subnet_prefix,
            )
        except ValueError as error:
            parser.error(str(error))

    try:
        ec2 = init_client(args.region, service="ec2", config=RETRY_CONFIG)
        if args.action == "create":
            return run_create(ec2, args, plan)
        if args.action == "list":
            return run_list(ec2, args)
        return run_destroy(ec2, args)
    except (NoCredentialsError, BotoCoreError) as error:
        print(f"AWS connection error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
