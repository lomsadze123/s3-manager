"""Tests for ec2_manager.py with a fake EC2 client (no AWS calls, no network)."""

import argparse
import stat
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import pytest
import requests
from botocore.exceptions import NoCredentialsError, WaiterError

import ec2_manager
from tests.conftest import make_client_error

VPC = "vpc-0123456789abcdef0"
OTHER_VPC = "vpc-0aaaaaaaaaaaaaaaa"
SUBNET = "subnet-0fedcba9876543210"
PUBLIC_IP = "3.85.10.20"
MY_IP = "203.0.113.7"

PUBLIC_TABLE = {
    "RouteTableId": "rtb-public",
    "Routes": [
        {"DestinationCidrBlock": "10.0.0.0/16", "GatewayId": "local", "State": "active"},
        {"DestinationCidrBlock": "0.0.0.0/0", "GatewayId": "igw-1", "State": "active"},
    ],
}
PRIVATE_TABLE = {
    "RouteTableId": "rtb-private",
    "Routes": [
        {"DestinationCidrBlock": "10.0.0.0/16", "GatewayId": "local", "State": "active"},
        {"DestinationCidrBlock": "0.0.0.0/0", "NatGatewayId": "nat-1", "State": "active"},
    ],
}


def image(image_id, created, name=None, arch="x86_64"):
    return {
        "ImageId": image_id,
        "CreationDate": created,
        "Name": name or f"al2023-ami-2023.6.{created[:10].replace('-', '')}.0-kernel-6.1-{arch}",
    }


def make_ec2_error(code, operation="DescribeVpcs", message="test error"):
    error = make_client_error(code)
    error.response["Error"]["Message"] = message
    error.operation_name = operation
    return error


@pytest.fixture
def ec2():
    """A fake EC2 client for a public subnet in VPC, with two AL2023 images and nothing launched yet."""
    fake = MagicMock()
    fake.describe_vpcs.return_value = {
        "Vpcs": [{"VpcId": VPC, "State": "available", "CidrBlock": "10.0.0.0/16"}]
    }
    fake.describe_subnets.return_value = {
        "Subnets": [
            {
                "SubnetId": SUBNET,
                "VpcId": VPC,
                "State": "available",
                "CidrBlock": "10.0.0.0/24",
                "AvailabilityZone": "us-east-1a",
                "AvailableIpAddressCount": 250,
            }
        ]
    }
    fake.describe_route_tables.return_value = {"RouteTables": [PUBLIC_TABLE]}
    fake.describe_images.return_value = {
        "Images": [
            image("ami-old", "2026-10-01T10:00:00.000Z"),
            image("ami-new", "2026-11-20T10:00:00.000Z"),
        ]
    }

    def describe_instances(**kwargs):
        if "InstanceIds" in kwargs:  # wait_until_running
            return {"Reservations": [{"Instances": [{"InstanceId": "i-1", "PublicIpAddress": PUBLIC_IP}]}]}
        return {"Reservations": []}  # find_instances: nothing launched yet

    fake.describe_instances.side_effect = describe_instances
    fake.create_key_pair.return_value = {
        "KeyName": "web1-key",
        "KeyMaterial": "-----BEGIN RSA PRIVATE KEY-----\nfake\n-----END RSA PRIVATE KEY-----\n",
    }
    fake.create_security_group.return_value = {"GroupId": "sg-1"}
    fake.run_instances.return_value = {"Instances": [{"InstanceId": "i-1"}]}
    fake.describe_security_groups.return_value = {"SecurityGroups": []}
    fake.describe_key_pairs.return_value = {"KeyPairs": []}
    return fake


def launch_args(tmp_path, **overrides):
    values = {
        "name": "web1",
        "vpc_id": VPC,
        "subnet_id": SUBNET,
        "custom_ssh_ip": None,
        "arch": "x86_64",
        "instance_type": None,
        "key_dir": str(tmp_path),
        "ssh_timeout": 30,
        "dry_run": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


# --------------------------------------------------------------------------- argparse types


@pytest.mark.parametrize(
    "prefix,text",
    [("vpc", VPC), ("vpc", "vpc-1a2b3c4d"), ("subnet", SUBNET), ("vpc", "  VPC-0123456789ABCDEF0 ")],
)
def test_aws_id_accepts(prefix, text):
    assert ec2_manager.aws_id(prefix)(text) == text.strip().lower()


@pytest.mark.parametrize(
    "prefix,text",
    [
        ("vpc", "vpc-xyz"),
        ("vpc", "vpc-123"),
        ("vpc", SUBNET),  # a subnet ID passed as --vpc-id
        ("subnet", VPC),
        ("subnet", "subnet-0fedcba98765432100"),  # 18 hex characters
        ("vpc", ""),
    ],
)
def test_aws_id_rejects(prefix, text):
    with pytest.raises(argparse.ArgumentTypeError, match="ID like"):
        ec2_manager.aws_id(prefix)(text)


@pytest.mark.parametrize(
    "text,expected",
    [(MY_IP, f"{MY_IP}/32"), (f"{MY_IP}/32", f"{MY_IP}/32"), ("203.0.113.0/24", "203.0.113.0/24")],
)
def test_ssh_cidr_accepts(text, expected):
    assert ec2_manager.ssh_cidr(text) == expected


@pytest.mark.parametrize("text", ["my-ip", "203.0.113.7/24", "300.1.1.1", "2001:db8::1"])
def test_ssh_cidr_rejects(text):
    with pytest.raises(argparse.ArgumentTypeError):
        ec2_manager.ssh_cidr(text)


@pytest.mark.parametrize("text", ["web 1", "-web", "a" * 64, "web/1", ""])
def test_resource_name_rejects(text):
    with pytest.raises(argparse.ArgumentTypeError):
        ec2_manager.resource_name(text)


# --------------------------------------------------------------------------- validation


def test_validate_vpc_and_subnet(ec2):
    assert ec2_manager.validate_vpc(ec2, VPC)["VpcId"] == VPC
    assert ec2_manager.validate_subnet(ec2, SUBNET, VPC)["AvailabilityZone"] == "us-east-1a"
    ec2.describe_vpcs.assert_called_once_with(VpcIds=[VPC])
    ec2.describe_subnets.assert_called_once_with(SubnetIds=[SUBNET])


def test_validate_vpc_not_available(ec2):
    ec2.describe_vpcs.return_value = {"Vpcs": [{"VpcId": VPC, "State": "pending"}]}
    with pytest.raises(RuntimeError, match="pending"):
        ec2_manager.validate_vpc(ec2, VPC)


def test_validate_vpc_not_found_error_propagates(ec2):
    ec2.describe_vpcs.side_effect = make_ec2_error("InvalidVpcID.NotFound")
    with pytest.raises(Exception) as error:
        ec2_manager.validate_vpc(ec2, VPC)
    assert error.value.response["Error"]["Code"] == "InvalidVpcID.NotFound"


def test_validate_subnet_in_other_vpc(ec2):
    with pytest.raises(ValueError, match=f"belongs to VPC {VPC}, not to {OTHER_VPC}"):
        ec2_manager.validate_subnet(ec2, SUBNET, OTHER_VPC)


def test_validate_subnet_full(ec2):
    ec2.describe_subnets.return_value["Subnets"][0]["AvailableIpAddressCount"] = 0
    with pytest.raises(RuntimeError, match="no free IP"):
        ec2_manager.validate_subnet(ec2, SUBNET, VPC)


def test_internet_gateway_route_explicit_association(ec2):
    assert ec2_manager.internet_gateway_route(ec2, SUBNET, VPC) == "igw-1"
    ec2.describe_route_tables.assert_called_once_with(
        Filters=[{"Name": "association.subnet-id", "Values": [SUBNET]}]
    )


def test_internet_gateway_route_falls_back_to_main_table(ec2):
    ec2.describe_route_tables.side_effect = [{"RouteTables": []}, {"RouteTables": [PUBLIC_TABLE]}]
    assert ec2_manager.internet_gateway_route(ec2, SUBNET, VPC) == "igw-1"
    main_filters = ec2.describe_route_tables.call_args_list[1].kwargs["Filters"]
    assert {"Name": "vpc-id", "Values": [VPC]} in main_filters
    assert {"Name": "association.main", "Values": ["true"]} in main_filters


def test_internet_gateway_route_private_subnet(ec2):
    ec2.describe_route_tables.return_value = {"RouteTables": [PRIVATE_TABLE]}
    assert ec2_manager.internet_gateway_route(ec2, SUBNET, VPC) is None


def test_internet_gateway_route_ignores_blackhole(ec2):
    blackhole = {"Routes": [{"DestinationCidrBlock": "0.0.0.0/0", "GatewayId": "igw-1", "State": "blackhole"}]}
    ec2.describe_route_tables.return_value = {"RouteTables": [blackhole]}
    assert ec2_manager.internet_gateway_route(ec2, SUBNET, VPC) is None


# --------------------------------------------------------------------------- AMI + IP


def test_find_latest_ami_picks_newest_official_image(ec2):
    assert ec2_manager.find_latest_al2023_ami(ec2)["ImageId"] == "ami-new"
    kwargs = ec2.describe_images.call_args.kwargs
    assert kwargs["Owners"] == ["amazon"]
    assert {"Name": "name", "Values": ["al2023-ami-2023.*-kernel-*-x86_64"]} in kwargs["Filters"]
    assert {"Name": "architecture", "Values": ["x86_64"]} in kwargs["Filters"]


def test_find_latest_ami_arm64_filter(ec2):
    ec2_manager.find_latest_al2023_ami(ec2, "arm64")
    filters = ec2.describe_images.call_args.kwargs["Filters"]
    assert {"Name": "name", "Values": ["al2023-ami-2023.*-kernel-*-arm64"]} in filters


def test_find_latest_ami_skips_minimal(ec2):
    ec2.describe_images.return_value["Images"].append(
        image("ami-minimal", "2026-12-01T10:00:00.000Z", name="al2023-ami-minimal-2023.6-kernel-6.1-x86_64")
    )
    assert ec2_manager.find_latest_al2023_ami(ec2)["ImageId"] == "ami-new"


def test_find_latest_ami_none_found(ec2):
    ec2.describe_images.return_value = {"Images": []}
    with pytest.raises(LookupError, match="Amazon Linux 2023"):
        ec2_manager.find_latest_al2023_ami(ec2)


def fake_response(text):
    response = MagicMock()
    response.text = text
    return response


def test_get_external_ip():
    with patch.object(ec2_manager.requests, "get", return_value=fake_response(f"{MY_IP}\n")) as get:
        assert ec2_manager.get_external_ip() == MY_IP
    get.assert_called_once_with("https://checkip.amazonaws.com", timeout=5)


def test_get_external_ip_uses_fallback_service():
    responses = [requests.ConnectionError("down"), fake_response(MY_IP)]
    with patch.object(ec2_manager.requests, "get", side_effect=responses) as get:
        assert ec2_manager.get_external_ip() == MY_IP
    assert get.call_args.args[0] == "https://api.ipify.org"


def test_get_external_ip_all_fail():
    with patch.object(ec2_manager.requests, "get", return_value=fake_response("<html>blocked</html>")):
        with pytest.raises(RuntimeError, match="--custom-ssh-ip"):
            ec2_manager.get_external_ip()


# --------------------------------------------------------------------------- create


def test_create_key_pair_saves_pem_with_0400(ec2, tmp_path):
    path = ec2_manager.create_key_pair(ec2, "web1", tmp_path)

    assert path == tmp_path / "web1-key.pem"
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    assert "BEGIN RSA PRIVATE KEY" in path.read_text()
    kwargs = ec2.create_key_pair.call_args.kwargs
    assert kwargs["KeyName"] == "web1-key"
    assert kwargs["KeyFormat"] == "pem"


def test_create_key_pair_refuses_existing_file(ec2, tmp_path):
    (tmp_path / "web1-key.pem").write_text("old key")
    with pytest.raises(FileExistsError):
        ec2_manager.create_key_pair(ec2, "web1", tmp_path)
    ec2.create_key_pair.assert_not_called()


def test_create_key_pair_deletes_aws_key_if_file_cannot_be_written(ec2, tmp_path):
    with patch.object(ec2_manager, "save_private_key", side_effect=PermissionError("read-only")):
        with pytest.raises(PermissionError):
            ec2_manager.create_key_pair(ec2, "web1", tmp_path)
    ec2.delete_key_pair.assert_called_once_with(KeyName="web1-key")


def test_security_group_allows_only_ssh_from_cidr(ec2):
    assert ec2_manager.create_ssh_security_group(ec2, "web1", VPC, f"{MY_IP}/32") == "sg-1"

    assert ec2.create_security_group.call_args.kwargs["GroupName"] == "web1-ssh-sg"
    assert ec2.create_security_group.call_args.kwargs["VpcId"] == VPC
    rules = ec2.authorize_security_group_ingress.call_args.kwargs["IpPermissions"]
    assert len(rules) == 1
    assert rules[0]["IpProtocol"] == "tcp"
    assert rules[0]["FromPort"] == rules[0]["ToPort"] == 22
    assert [ip["CidrIp"] for ip in rules[0]["IpRanges"]] == [f"{MY_IP}/32"]


def test_security_group_deleted_if_rule_fails(ec2):
    ec2.authorize_security_group_ingress.side_effect = make_ec2_error("UnauthorizedOperation")
    with pytest.raises(Exception):
        ec2_manager.create_ssh_security_group(ec2, "web1", VPC, f"{MY_IP}/32")
    ec2.delete_security_group.assert_called_once_with(GroupId="sg-1")


def test_launch_instance_arguments(ec2):
    assert ec2_manager.launch_instance(ec2, "web1", "ami-new", "t3.micro", SUBNET, "sg-1") == "i-1"

    kwargs = ec2.run_instances.call_args.kwargs
    assert kwargs["ImageId"] == "ami-new"
    assert kwargs["KeyName"] == "web1-key"
    assert kwargs["MinCount"] == kwargs["MaxCount"] == 1
    interface = kwargs["NetworkInterfaces"][0]
    assert interface["SubnetId"] == SUBNET
    assert interface["Groups"] == ["sg-1"]
    assert interface["AssociatePublicIpAddress"] is True
    tags = kwargs["TagSpecifications"][0]["Tags"]
    assert {"Key": "Name", "Value": "web1"} in tags
    assert {"Key": "ManagedBy", "Value": "ec2_manager"} in tags


def test_wait_until_running_returns_public_ip(ec2):
    assert ec2_manager.wait_until_running(ec2, "i-1") == PUBLIC_IP
    ec2.get_waiter.assert_called_once_with("instance_running")


def test_wait_until_running_without_public_ip(ec2):
    ec2.describe_instances.side_effect = None
    ec2.describe_instances.return_value = {"Reservations": [{"Instances": [{"InstanceId": "i-1"}]}]}
    with pytest.raises(RuntimeError, match="no public IP"):
        ec2_manager.wait_until_running(ec2, "i-1")


# --------------------------------------------------------------------------- port 22


def ssh_connection(banner=b"SSH-2.0-OpenSSH_8.7\r\n"):
    connection = MagicMock()
    connection.__enter__.return_value.recv.return_value = banner
    return connection


def test_wait_for_port_retries_until_ssh_answers():
    attempts = [ConnectionRefusedError("refused"), TimeoutError("timed out"), ssh_connection()]
    with patch.object(ec2_manager.socket, "create_connection", side_effect=attempts) as connect, \
            patch.object(ec2_manager.time, "sleep") as sleep:
        assert ec2_manager.wait_for_port(PUBLIC_IP, timeout=60, interval=5) == "SSH-2.0-OpenSSH_8.7"
    assert connect.call_count == 3
    connect.assert_called_with((PUBLIC_IP, 22), timeout=5)
    assert sleep.call_count == 2


def test_wait_for_port_times_out():
    clock = iter(range(0, 1000, 10))  # every monotonic() call is 10 seconds later
    with patch.object(ec2_manager.socket, "create_connection", side_effect=ConnectionRefusedError("refused")), \
            patch.object(ec2_manager.time, "monotonic", side_effect=lambda: next(clock)), \
            patch.object(ec2_manager.time, "sleep"):
        with pytest.raises(TimeoutError, match="not reachable within 30 seconds"):
            ec2_manager.wait_for_port(PUBLIC_IP, timeout=30, interval=5)


# --------------------------------------------------------------------------- launch + rollback


def test_prepare_launch_uses_external_ip_and_default_type(ec2, tmp_path):
    with patch.object(ec2_manager, "get_external_ip", return_value=MY_IP):
        plan = ec2_manager.prepare_launch(ec2, launch_args(tmp_path))
    assert plan["ssh_cidr"] == f"{MY_IP}/32"
    assert plan["instance_type"] == "t3.micro"
    assert plan["ami"]["ImageId"] == "ami-new"
    assert plan["internet_gateway"] == "igw-1"
    assert plan["key_file"] == tmp_path / "web1-key.pem"


def test_prepare_launch_custom_ip_skips_lookup(ec2, tmp_path):
    with patch.object(ec2_manager, "get_external_ip") as lookup:
        plan = ec2_manager.prepare_launch(ec2, launch_args(tmp_path, custom_ssh_ip="198.51.100.0/24", arch="arm64"))
    lookup.assert_not_called()
    assert plan["ssh_cidr"] == "198.51.100.0/24"
    assert plan["instance_type"] == "t4g.micro"


def test_prepare_launch_refuses_existing_instance(ec2, tmp_path):
    ec2.describe_instances.side_effect = None
    ec2.describe_instances.return_value = {"Reservations": [{"Instances": [{"InstanceId": "i-old"}]}]}
    with pytest.raises(RuntimeError, match="already exists"):
        ec2_manager.prepare_launch(ec2, launch_args(tmp_path, custom_ssh_ip=f"{MY_IP}/32"))


def test_prepare_launch_private_subnet_only_warns(ec2, tmp_path, caplog):
    ec2.describe_route_tables.return_value = {"RouteTables": [PRIVATE_TABLE]}
    plan = ec2_manager.prepare_launch(ec2, launch_args(tmp_path, custom_ssh_ip=f"{MY_IP}/32"))
    assert plan["internet_gateway"] is None
    assert "port 22 check will fail" in caplog.text


def test_create_resources(ec2, tmp_path):
    plan = ec2_manager.prepare_launch(ec2, launch_args(tmp_path, custom_ssh_ip=f"{MY_IP}/32"))
    created = ec2_manager.create_resources(ec2, plan)
    assert created == {
        "key_file": tmp_path / "web1-key.pem",
        "key_name": "web1-key",
        "security_group_id": "sg-1",
        "instance_id": "i-1",
        "public_ip": PUBLIC_IP,
    }


def test_create_resources_rolls_back_when_run_instances_fails(ec2, tmp_path):
    plan = ec2_manager.prepare_launch(ec2, launch_args(tmp_path, custom_ssh_ip=f"{MY_IP}/32"))
    ec2.run_instances.side_effect = make_ec2_error("InsufficientInstanceCapacity", "RunInstances")

    with pytest.raises(Exception):
        ec2_manager.create_resources(ec2, plan)

    ec2.terminate_instances.assert_not_called()
    ec2.delete_security_group.assert_called_once_with(GroupId="sg-1")
    ec2.delete_key_pair.assert_called_once_with(KeyName="web1-key")
    assert not (tmp_path / "web1-key.pem").exists()


def test_create_resources_rolls_back_instance_when_waiter_fails(ec2, tmp_path):
    plan = ec2_manager.prepare_launch(ec2, launch_args(tmp_path, custom_ssh_ip=f"{MY_IP}/32"))
    running = MagicMock()
    running.wait.side_effect = WaiterError("InstanceRunning", "terminated", {})
    ec2.get_waiter.side_effect = lambda name: running if name == "instance_running" else MagicMock()

    with pytest.raises(WaiterError):
        ec2_manager.create_resources(ec2, plan)

    ec2.terminate_instances.assert_called_once_with(InstanceIds=["i-1"])
    ec2.delete_security_group.assert_called_once_with(GroupId="sg-1")
    assert not (tmp_path / "web1-key.pem").exists()


# --------------------------------------------------------------------------- terminate


def test_terminate_deletes_in_safe_order(ec2, tmp_path):
    ec2.describe_instances.side_effect = None
    ec2.describe_instances.return_value = {"Reservations": [{"Instances": [{"InstanceId": "i-1"}]}]}
    ec2.describe_security_groups.return_value = {"SecurityGroups": [{"GroupId": "sg-1"}]}
    ec2.describe_key_pairs.return_value = {"KeyPairs": [{"KeyName": "web1-key"}]}
    pem = tmp_path / "web1-key.pem"
    ec2_manager.save_private_key(pem, "key")

    deleted = ec2_manager.terminate(ec2, "web1", tmp_path)

    assert deleted == ["i-1", "sg-1", "web1-key", str(pem)]
    assert not pem.exists()
    names = [c[0] for c in ec2.method_calls if not c[0].startswith("describe")]
    assert names.index("terminate_instances") < names.index("get_waiter") < names.index(
        "delete_security_group"
    ) < names.index("delete_key_pair")
    ec2.get_waiter.assert_called_with("instance_terminated")
    filters = ec2.describe_instances.call_args.kwargs["Filters"]
    assert {"Name": "tag:ManagedBy", "Values": ["ec2_manager"]} in filters


def test_terminate_nothing_found(ec2, tmp_path):
    with pytest.raises(LookupError, match="Nothing named 'web1'"):
        ec2_manager.terminate(ec2, "web1", tmp_path)


def test_terminate_keeps_unrelated_pem(ec2, tmp_path):
    ec2.describe_security_groups.return_value = {"SecurityGroups": [{"GroupId": "sg-1"}]}
    pem = tmp_path / "web1-key.pem"
    pem.write_text("someone else's key")
    ec2_manager.terminate(ec2, "web1", tmp_path)
    assert pem.exists()


def test_delete_security_group_retries_dependency_violation(ec2):
    ec2.delete_security_group.side_effect = [make_ec2_error("DependencyViolation"), None]
    with patch.object(ec2_manager.time, "sleep"):
        ec2_manager.delete_security_group(ec2, "sg-1")
    assert ec2.delete_security_group.call_args_list == [call(GroupId="sg-1")] * 2


# --------------------------------------------------------------------------- errors


def test_format_permission_denied_strips_encoded_blob():
    error = make_ec2_error(
        "UnauthorizedOperation",
        "RunInstances",
        "You are not authorized to perform this operation. Encoded authorization failure message: AbC123xyz",
    )
    text = ec2_manager.format_aws_error(error)
    assert text.startswith("Error [UnauthorizedOperation] Permission denied: You are not authorized")
    assert "(RunInstances)" in text
    assert "AbC123xyz" not in text
    assert "Hint:" in text


def test_format_invalid_id():
    error = make_ec2_error(
        "InvalidVpcID.NotFound", "DescribeVpcs", f"The vpc ID '{VPC}' does not exist"
    )
    text = ec2_manager.format_aws_error(error)
    assert text.startswith(f"Error [InvalidVpcID.NotFound] Invalid ID: The vpc ID '{VPC}' does not exist")
    assert "--region" in text


def test_format_unknown_code():
    text = ec2_manager.format_aws_error(make_ec2_error("SomethingNew", "RunInstances", "odd"))
    assert text == "Error [SomethingNew]: odd (RunInstances)"


def test_describe_error_other_kinds():
    assert "no AWS credentials" in ec2_manager.describe_error(NoCredentialsError())
    waiter = WaiterError("InstanceRunning", "Waiter encountered a terminal failure state", {})
    assert "InstanceRunning" in ec2_manager.describe_error(waiter)
    assert ec2_manager.describe_error(LookupError("gone")) == "Error: gone"


# --------------------------------------------------------------------------- CLI


def run_cli(argv, fake_client):
    with patch.object(ec2_manager, "init_client", return_value=fake_client) as init:
        return ec2_manager.main(argv), init


def base_argv(tmp_path, *extra):
    return ["launch", "--name", "web1", "--vpc-id", VPC, "--subnet-id", SUBNET,
            "--key-dir", str(tmp_path), *extra]


@pytest.mark.parametrize(
    "argv",
    [
        ["launch", "--name", "web1", "--vpc-id", "vpc-bad", "--subnet-id", SUBNET],
        ["launch", "--name", "web1", "--vpc-id", VPC, "--subnet-id", "sub-123"],
        ["launch", "--name", "web1", "--vpc-id", VPC],
        ["launch", "--name", "web 1", "--vpc-id", VPC, "--subnet-id", SUBNET],
        ["launch", "--name", "web1", "--vpc-id", VPC, "--subnet-id", SUBNET, "--custom-ssh-ip", "home"],
        ["launch", "--name", "web1", "--vpc-id", VPC, "--subnet-id", SUBNET, "--arch", "sparc"],
        ["terminate"],
        [],
    ],
)
def test_cli_rejects_bad_args_before_calling_aws(argv, ec2):
    with patch.object(ec2_manager, "init_client") as init:
        with pytest.raises(SystemExit) as error:
            ec2_manager.main(argv)
    assert error.value.code == 2
    init.assert_not_called()


def test_cli_bad_id_message(capsys):
    with pytest.raises(SystemExit):
        ec2_manager.main(["launch", "--name", "w", "--vpc-id", "vpc-xyz", "--subnet-id", SUBNET])
    assert "'vpc-xyz' is not a VPC ID like vpc-0123456789abcdef0" in capsys.readouterr().err


def test_cli_launch_success(ec2, tmp_path, capsys):
    with patch.object(ec2_manager, "get_external_ip", return_value=MY_IP), \
            patch.object(ec2_manager, "wait_for_port", return_value="SSH-2.0-OpenSSH_8.7") as port:
        code, init = run_cli(base_argv(tmp_path), ec2)

    assert code == 0
    init.assert_called_once_with(None, service="ec2", config=ec2_manager.RETRY_CONFIG)
    port.assert_called_once_with(PUBLIC_IP, 22, ec2_manager.DEFAULT_SSH_TIMEOUT)
    out = capsys.readouterr().out
    assert "i-1" in out
    assert f"22/tcp from {MY_IP}/32" in out
    assert "Port 22 reachable: SSH-2.0-OpenSSH_8.7" in out
    assert f"ssh -i {tmp_path / 'web1-key.pem'} ec2-user@{PUBLIC_IP}" in out
    assert stat.S_IMODE((tmp_path / "web1-key.pem").stat().st_mode) == 0o400


def test_cli_dry_run_creates_nothing(ec2, tmp_path, capsys):
    code, _ = run_cli(base_argv(tmp_path, "--dry-run", "--custom-ssh-ip", MY_IP), ec2)

    assert code == 0
    ec2.create_key_pair.assert_not_called()
    ec2.create_security_group.assert_not_called()
    ec2.run_instances.assert_not_called()
    out = capsys.readouterr().out
    assert "Dry run" in out
    assert "ami-new" in out
    assert not (tmp_path / "web1-key.pem").exists()


def test_cli_port_timeout_keeps_instance(ec2, tmp_path, capsys):
    with patch.object(ec2_manager, "wait_for_port", side_effect=TimeoutError("not reachable")):
        code, _ = run_cli(base_argv(tmp_path, "--custom-ssh-ip", MY_IP), ec2)

    assert code == 1
    ec2.terminate_instances.assert_not_called()
    err = capsys.readouterr().err
    assert "terminate --name web1" in err


def test_cli_aws_error_is_clean(ec2, tmp_path, capsys):
    ec2.describe_subnets.side_effect = make_ec2_error(
        "InvalidSubnetID.NotFound", "DescribeSubnets", f"The subnet ID '{SUBNET}' does not exist"
    )
    code, _ = run_cli(base_argv(tmp_path, "--custom-ssh-ip", MY_IP), ec2)

    assert code == 1
    err = capsys.readouterr().err
    assert "Error [InvalidSubnetID.NotFound] Invalid ID:" in err
    assert "Traceback" not in err


def test_cli_permission_denied(ec2, tmp_path, capsys):
    ec2.describe_vpcs.side_effect = make_ec2_error(
        "UnauthorizedOperation", "DescribeVpcs", "You are not authorized to perform this operation."
    )
    code, _ = run_cli(base_argv(tmp_path, "--custom-ssh-ip", MY_IP), ec2)
    assert code == 1
    assert "Permission denied" in capsys.readouterr().err


def test_cli_terminate(ec2, tmp_path, capsys):
    ec2.describe_security_groups.return_value = {"SecurityGroups": [{"GroupId": "sg-1"}]}
    code, _ = run_cli(["terminate", "--name", "web1", "--key-dir", str(tmp_path)], ec2)
    assert code == 0
    assert "sg-1" in capsys.readouterr().out


def test_cli_terminate_not_found(ec2, tmp_path, capsys):
    code, _ = run_cli(["terminate", "--name", "web1", "--key-dir", str(tmp_path)], ec2)
    assert code == 1
    assert "Nothing named 'web1'" in capsys.readouterr().err
