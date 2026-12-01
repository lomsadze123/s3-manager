"""Tests for vpc_manager.py with a fake EC2 client (no AWS calls)."""

import ipaddress
import itertools
from unittest.mock import MagicMock, patch

import pytest
from botocore.config import Config

import vpc_manager
from s3_manager import client as client_module
from tests.conftest import make_client_error


def tag_value(call, key):
    tags = call.kwargs["TagSpecifications"][0]["Tags"]
    return next(tag["Value"] for tag in tags if tag["Key"] == key)


@pytest.fixture
def ec2():
    """A fake EC2 client that answers every create_* call with a predictable ID.

    Subnets get subnet-1, subnet-2, ... in creation order. Route tables get rtb-public /
    rtb-private, taken from their Name tag.
    """
    fake = MagicMock()
    fake.describe_vpcs.return_value = {"Vpcs": []}
    fake.create_vpc.return_value = {"Vpc": {"VpcId": "vpc-1"}}
    fake.create_internet_gateway.return_value = {"InternetGateway": {"InternetGatewayId": "igw-1"}}
    fake.describe_availability_zones.return_value = {
        "AvailabilityZones": [{"ZoneName": "us-east-1a"}, {"ZoneName": "us-east-1b"}]
    }
    counter = itertools.count(1)
    fake.create_subnet.side_effect = lambda **kwargs: {"Subnet": {"SubnetId": f"subnet-{next(counter)}"}}
    # Name tag "my-vpc-public-rt" -> "rtb-public"
    fake.create_route_table.side_effect = lambda **kwargs: {
        "RouteTable": {"RouteTableId": "rtb-" + kwargs["TagSpecifications"][0]["Tags"][0]["Value"].split("-")[-2]}
    }
    fake.allocate_address.return_value = {"AllocationId": "eipalloc-1"}
    fake.create_nat_gateway.return_value = {"NatGateway": {"NatGatewayId": "nat-1"}}
    fake.describe_nat_gateways.return_value = {"NatGateways": []}
    fake.describe_addresses.return_value = {"Addresses": []}
    return fake


@pytest.fixture
def existing_vpc(ec2):
    """The fake client now describes a VPC created earlier, with IGW, subnets and route tables."""
    ec2.describe_vpcs.return_value = {
        "Vpcs": [
            {"VpcId": "vpc-1", "CidrBlock": "10.0.0.0/16", "Tags": [{"Key": "Name", "Value": "my-vpc"}]}
        ]
    }
    ec2.describe_internet_gateways.return_value = {"InternetGateways": [{"InternetGatewayId": "igw-1"}]}
    ec2.describe_subnets.return_value = {
        "Subnets": [
            {
                "SubnetId": "subnet-1",
                "CidrBlock": "10.0.0.0/24",
                "AvailabilityZone": "us-east-1a",
                "Tags": [{"Key": "Name", "Value": "my-vpc-public-1"}, {"Key": "Tier", "Value": "public"}],
            },
            {
                "SubnetId": "subnet-2",
                "CidrBlock": "10.0.1.0/24",
                "AvailabilityZone": "us-east-1a",
                "Tags": [{"Key": "Name", "Value": "my-vpc-private-1"}, {"Key": "Tier", "Value": "private"}],
            },
        ]
    }
    ec2.describe_route_tables.return_value = {
        "RouteTables": [
            {"RouteTableId": "rtb-main", "Associations": [{"Main": True, "RouteTableAssociationId": "a-0"}]},
            {"RouteTableId": "rtb-public", "Associations": []},
            {"RouteTableId": "rtb-private", "Associations": []},
        ]
    }
    return ec2


@pytest.fixture
def with_nat(existing_vpc):
    """The existing VPC also has a NAT gateway, and one Elastic IP was left over by a failed create."""
    existing_vpc.describe_nat_gateways.return_value = {
        "NatGateways": [
            {"NatGatewayId": "nat-1", "NatGatewayAddresses": [{"AllocationId": "eipalloc-1"}]}
        ]
    }
    existing_vpc.describe_addresses.return_value = {
        "Addresses": [{"AllocationId": "eipalloc-1"}, {"AllocationId": "eipalloc-leak"}]
    }
    return existing_vpc


def make_plan(public=1, private=1, zones=("us-east-1a",), vpc_cidr="10.0.0.0/16", prefix=24):
    plan = vpc_manager.plan_subnets("my-vpc", vpc_cidr, public, private, prefix)
    return vpc_manager.assign_zones(plan, list(zones))


# --------------------------------------------------------------------------- argparse types


@pytest.mark.parametrize("text, value", [("0", 0), ("7", 7), ("200", 200)])
def test_non_negative_int_accepts(text, value):
    assert vpc_manager.non_negative_int(text) == value


@pytest.mark.parametrize("text", ["-1", "abc", "2.5"])
def test_non_negative_int_rejects(text):
    with pytest.raises(vpc_manager.argparse.ArgumentTypeError):
        vpc_manager.non_negative_int(text)


def test_positive_int_rejects_zero():
    with pytest.raises(vpc_manager.argparse.ArgumentTypeError):
        vpc_manager.positive_int("0")


@pytest.mark.parametrize("text", ["24", "/24"])
def test_prefix_length_accepts_both_forms(text):
    assert vpc_manager.prefix_length(text) == 24


# --------------------------------------------------------------------------- subnet planning


def test_plan_default_one_public_one_private():
    assert vpc_manager.plan_subnets("my-vpc", "10.0.0.0/16", 1, 1) == [
        {"name": "my-vpc-public-1", "cidr": "10.0.0.0/24", "public": True, "index": 1},
        {"name": "my-vpc-private-1", "cidr": "10.0.1.0/24", "public": False, "index": 1},
    ]


def test_plan_n_subnets_are_sequential_inside_vpc_and_never_overlap():
    plan = vpc_manager.plan_subnets("my-vpc", "10.0.0.0/16", 3, 5)

    assert [s["name"] for s in plan] == [
        "my-vpc-public-1", "my-vpc-public-2", "my-vpc-public-3",
        "my-vpc-private-1", "my-vpc-private-2", "my-vpc-private-3", "my-vpc-private-4",
        "my-vpc-private-5",
    ]
    assert [s["cidr"] for s in plan] == [f"10.0.{i}.0/24" for i in range(8)]
    networks = [ipaddress.ip_network(s["cidr"]) for s in plan]
    vpc = ipaddress.ip_network("10.0.0.0/16")
    assert all(network.subnet_of(vpc) for network in networks)
    assert not any(a.overlaps(b) for a, b in itertools.combinations(networks, 2))


def test_plan_only_public_or_only_private():
    assert all(s["public"] for s in vpc_manager.plan_subnets("x", "10.0.0.0/16", 2, 0))
    assert not any(s["public"] for s in vpc_manager.plan_subnets("x", "10.0.0.0/16", 0, 2))


def test_plan_allows_exactly_200_subnets():
    plan = vpc_manager.plan_subnets("x", "10.0.0.0/16", 100, 100)

    assert len(plan) == 200
    assert plan[-1] == {"name": "x-private-100", "cidr": "10.0.199.0/24", "public": False, "index": 100}


@pytest.mark.parametrize("public, private", [(150, 51), (201, 0), (0, 0)])
def test_plan_rejects_more_than_200_or_none(public, private):
    with pytest.raises(ValueError, match="between 1 and 200"):
        vpc_manager.plan_subnets("x", "10.0.0.0/16", public, private)


def test_plan_uses_subnet_prefix():
    plan = vpc_manager.plan_subnets("x", "10.0.0.0/16", 1, 1, prefix=20)
    assert [s["cidr"] for s in plan] == ["10.0.0.0/20", "10.0.16.0/20"]


def test_plan_rejects_too_many_subnets_for_vpc_and_suggests_prefix():
    with pytest.raises(ValueError, match=r"fits only 16 /24 subnets, 20 requested.*--subnet-prefix 25"):
        vpc_manager.plan_subnets("x", "10.0.0.0/20", 10, 10)


def test_plan_suggests_bigger_vpc_when_no_prefix_fits():
    with pytest.raises(ValueError, match="bigger --vpc-cidr"):
        vpc_manager.plan_subnets("x", "10.0.0.0/24", 100, 100, prefix=28)


@pytest.mark.parametrize("prefix", [15, 29])
def test_plan_rejects_prefix_outside_range(prefix):
    with pytest.raises(ValueError, match="must be between /16"):
        vpc_manager.plan_subnets("x", "10.0.0.0/16", 1, 1, prefix=prefix)


@pytest.mark.parametrize(
    "vpc_cidr, message",
    [
        ("not-a-cidr", "not valid"),
        ("10.0.0.1/16", "host bits"),
        ("10.0.0.0/33", "not valid"),
        ("fd00::/56", "IPv4"),
        ("10.0.0.0/8", "prefix"),
    ],
)
def test_plan_rejects_bad_vpc_cidr(vpc_cidr, message):
    with pytest.raises(ValueError, match=message):
        vpc_manager.plan_subnets("x", vpc_cidr, 1, 1)


def test_assign_zones_round_robin_per_kind():
    plan = make_plan(public=3, private=2, zones=("a", "b"))

    assert [s["az"] for s in plan if s["public"]] == ["a", "b", "a"]
    assert [s["az"] for s in plan if not s["public"]] == ["a", "b"]


def test_assign_zones_needs_a_zone():
    with pytest.raises(ValueError):
        vpc_manager.assign_zones(vpc_manager.plan_subnets("x", "10.0.0.0/16", 1, 1), [])


def test_get_availability_zones(ec2):
    assert vpc_manager.get_availability_zones(ec2) == ["us-east-1a", "us-east-1b"]
    assert vpc_manager.get_availability_zones(ec2, 1) == ["us-east-1a"]


def test_get_availability_zones_count_too_big(ec2):
    with pytest.raises(RuntimeError, match="more than the 2 available zones"):
        vpc_manager.get_availability_zones(ec2, 3)


def test_get_availability_zones_none_available(ec2):
    ec2.describe_availability_zones.return_value = {"AvailabilityZones": []}
    with pytest.raises(RuntimeError, match="No available"):
        vpc_manager.get_availability_zones(ec2)


# --------------------------------------------------------------------------- create


def test_create_builds_everything(ec2):
    resources = vpc_manager.create_infrastructure(ec2, "my-vpc", "10.0.0.0/16", make_plan(2, 3))

    assert resources["vpc"] == "vpc-1"
    assert resources["internet_gateway"] == "igw-1"
    assert [s["id"] for s in resources["subnets"]] == [f"subnet-{i}" for i in range(1, 6)]
    assert resources["public_route_table"] == "rtb-public"
    assert resources["private_route_table"] == "rtb-private"
    assert "nat_gateway" not in resources
    assert ec2.create_vpc.call_args.kwargs["CidrBlock"] == "10.0.0.0/16"
    ec2.attach_internet_gateway.assert_called_once_with(InternetGatewayId="igw-1", VpcId="vpc-1")
    ec2.allocate_address.assert_not_called()
    ec2.create_nat_gateway.assert_not_called()


def test_create_sends_plan_cidr_and_zone(ec2):
    vpc_manager.create_infrastructure(
        ec2, "my-vpc", "10.0.0.0/16", make_plan(2, 1, zones=("us-east-1a", "us-east-1b"))
    )

    sent = [(c.kwargs["CidrBlock"], c.kwargs["AvailabilityZone"]) for c in ec2.create_subnet.call_args_list]
    assert sent == [
        ("10.0.0.0/24", "us-east-1a"),
        ("10.0.1.0/24", "us-east-1b"),
        ("10.0.2.0/24", "us-east-1a"),
    ]


def test_only_public_subnets_get_public_ips(ec2):
    vpc_manager.create_infrastructure(ec2, "my-vpc", "10.0.0.0/16", make_plan(2, 3))

    changed = [c.kwargs for c in ec2.modify_subnet_attribute.call_args_list]
    assert changed == [
        {"SubnetId": "subnet-1", "MapPublicIpOnLaunch": {"Value": True}},
        {"SubnetId": "subnet-2", "MapPublicIpOnLaunch": {"Value": True}},
    ]


def test_create_tags_every_resource(ec2):
    vpc_manager.create_infrastructure(ec2, "my-vpc", "10.0.0.0/16", make_plan(2, 1))

    assert tag_value(ec2.create_vpc.call_args, "Name") == "my-vpc"
    assert tag_value(ec2.create_internet_gateway.call_args, "Name") == "my-vpc-igw"
    subnet_calls = ec2.create_subnet.call_args_list
    assert [tag_value(c, "Name") for c in subnet_calls] == [
        "my-vpc-public-1", "my-vpc-public-2", "my-vpc-private-1"
    ]
    assert [tag_value(c, "Tier") for c in subnet_calls] == ["public", "public", "private"]
    rt_names = [tag_value(c, "Name") for c in ec2.create_route_table.call_args_list]
    assert rt_names == ["my-vpc-public-rt", "my-vpc-private-rt"]
    assert tag_value(ec2.create_vpc.call_args, "ManagedBy") == "vpc_manager"


def test_subnets_share_one_route_table_per_kind(ec2):
    vpc_manager.create_infrastructure(ec2, "my-vpc", "10.0.0.0/16", make_plan(2, 3))

    assert ec2.create_route_table.call_count == 2
    ec2.create_route.assert_called_once_with(
        RouteTableId="rtb-public", DestinationCidrBlock="0.0.0.0/0", GatewayId="igw-1"
    )
    associations = [c.kwargs for c in ec2.associate_route_table.call_args_list]
    assert associations == [
        {"RouteTableId": "rtb-public", "SubnetId": "subnet-1"},
        {"RouteTableId": "rtb-public", "SubnetId": "subnet-2"},
        {"RouteTableId": "rtb-private", "SubnetId": "subnet-3"},
        {"RouteTableId": "rtb-private", "SubnetId": "subnet-4"},
        {"RouteTableId": "rtb-private", "SubnetId": "subnet-5"},
    ]


def test_no_route_table_for_a_kind_without_subnets(ec2):
    resources = vpc_manager.create_infrastructure(ec2, "my-vpc", "10.0.0.0/16", make_plan(2, 0))

    assert ec2.create_route_table.call_count == 1
    assert "private_route_table" not in resources


def test_create_200_subnets_with_two_route_tables(ec2):
    vpc_manager.create_infrastructure(ec2, "my-vpc", "10.0.0.0/16", make_plan(100, 100))

    assert ec2.create_subnet.call_count == 200
    assert ec2.associate_route_table.call_count == 200
    assert ec2.create_route_table.call_count == 2


def test_create_with_nat_routes_private_subnets_through_it(ec2):
    resources = vpc_manager.create_infrastructure(
        ec2, "my-vpc", "10.0.0.0/16", make_plan(2, 2), nat=True
    )

    ec2.allocate_address.assert_called_once()
    assert ec2.allocate_address.call_args.kwargs["Domain"] == "vpc"
    assert tag_value(ec2.allocate_address.call_args, "Name") == "my-vpc-nat-eip"
    ec2.create_nat_gateway.assert_called_once()
    nat_call = ec2.create_nat_gateway.call_args.kwargs
    assert (nat_call["SubnetId"], nat_call["AllocationId"]) == ("subnet-1", "eipalloc-1")
    ec2.get_waiter.assert_any_call("nat_gateway_available")
    routes = [c.kwargs for c in ec2.create_route.call_args_list]
    assert routes == [
        {"RouteTableId": "rtb-public", "DestinationCidrBlock": "0.0.0.0/0", "GatewayId": "igw-1"},
        {"RouteTableId": "rtb-private", "DestinationCidrBlock": "0.0.0.0/0", "NatGatewayId": "nat-1"},
    ]
    assert resources["nat_gateway"] == "nat-1"
    assert resources["elastic_ip"] == "eipalloc-1"


def test_create_nat_needs_public_and_private(ec2):
    with pytest.raises(ValueError, match="--nat"):
        vpc_manager.create_infrastructure(ec2, "my-vpc", "10.0.0.0/16", make_plan(0, 2), nat=True)
    ec2.create_vpc.assert_not_called()


def test_create_refuses_existing_name(ec2):
    ec2.describe_vpcs.return_value = {"Vpcs": [{"VpcId": "vpc-old"}]}

    with pytest.raises(RuntimeError, match="already exists"):
        vpc_manager.create_infrastructure(ec2, "my-vpc", "10.0.0.0/16", make_plan())
    ec2.create_vpc.assert_not_called()


# --------------------------------------------------------------------------- list


def test_list_vpcs_with_subnets_sorted(existing_vpc):
    existing_vpc.describe_subnets.return_value["Subnets"].append(
        # made by an older version of the script: no Tier tag, public IPs on
        {"SubnetId": "subnet-old", "CidrBlock": "10.0.2.0/24", "MapPublicIpOnLaunch": True}
    )

    vpcs = vpc_manager.list_vpcs(existing_vpc)

    assert len(vpcs) == 1
    assert (vpcs[0]["id"], vpcs[0]["name"], vpcs[0]["cidr"]) == ("vpc-1", "my-vpc", "10.0.0.0/16")
    assert [(s["id"], s["tier"]) for s in vpcs[0]["subnets"]] == [
        ("subnet-1", "public"),
        ("subnet-old", "public"),
        ("subnet-2", "private"),
    ]


def test_list_vpcs_filters(existing_vpc):
    vpc_manager.list_vpcs(existing_vpc)
    assert existing_vpc.describe_vpcs.call_args.kwargs["Filters"] == [
        {"Name": "tag:ManagedBy", "Values": ["vpc_manager"]}
    ]

    vpc_manager.list_vpcs(existing_vpc, "my-vpc")
    assert {"Name": "tag:Name", "Values": ["my-vpc"]} in existing_vpc.describe_vpcs.call_args.kwargs["Filters"]


# --------------------------------------------------------------------------- destroy


def test_destroy_deletes_in_safe_order(existing_vpc):
    deleted = vpc_manager.destroy_infrastructure(existing_vpc, "my-vpc")

    order = [name for name, _, _ in existing_vpc.mock_calls if name.startswith(("detach", "delete"))]
    assert order == [
        "detach_internet_gateway",
        "delete_internet_gateway",
        "delete_subnet",
        "delete_subnet",
        "delete_route_table",
        "delete_route_table",
        "delete_vpc",
    ]
    assert deleted == ["igw-1", "subnet-1", "subnet-2", "rtb-public", "rtb-private", "vpc-1"]
    existing_vpc.get_waiter.assert_not_called()


def test_destroy_removes_nat_and_elastic_ips_before_igw(with_nat):
    deleted = vpc_manager.destroy_infrastructure(with_nat, "my-vpc")

    watched = ("delete_nat_gateway", "get_waiter", "release_address", "detach_internet_gateway")
    order = [name for name, _, _ in with_nat.mock_calls if name in watched]
    assert order == [
        "delete_nat_gateway",
        "get_waiter",
        "release_address",
        "release_address",
        "detach_internet_gateway",
    ]
    with_nat.get_waiter.assert_called_once_with("nat_gateway_deleted")
    released = [c.kwargs["AllocationId"] for c in with_nat.release_address.call_args_list]
    assert released == ["eipalloc-1", "eipalloc-leak"]
    assert deleted[:4] == ["nat-1", "eipalloc-1", "eipalloc-leak", "igw-1"]


def test_destroy_only_looks_at_live_nat_gateways(with_nat):
    vpc_manager.destroy_infrastructure(with_nat, "my-vpc")

    filters = with_nat.describe_nat_gateways.call_args.kwargs["Filters"]
    assert {"Name": "vpc-id", "Values": ["vpc-1"]} in filters
    assert {"Name": "state", "Values": ["pending", "available"]} in filters


def test_destroy_keeps_main_route_table(existing_vpc):
    vpc_manager.destroy_infrastructure(existing_vpc, "my-vpc")

    deleted_tables = [c.kwargs["RouteTableId"] for c in existing_vpc.delete_route_table.call_args_list]
    assert "rtb-main" not in deleted_tables


def test_destroy_disassociates_leftover_associations(existing_vpc):
    existing_vpc.describe_route_tables.return_value = {
        "RouteTables": [
            {"RouteTableId": "rtb-public", "Associations": [{"RouteTableAssociationId": "assoc-1"}]}
        ]
    }

    vpc_manager.destroy_infrastructure(existing_vpc, "my-vpc")

    existing_vpc.disassociate_route_table.assert_called_once_with(AssociationId="assoc-1")


def test_destroy_handles_partial_setup(existing_vpc):
    existing_vpc.describe_internet_gateways.return_value = {"InternetGateways": []}
    existing_vpc.describe_subnets.return_value = {"Subnets": []}
    existing_vpc.describe_route_tables.return_value = {"RouteTables": []}

    assert vpc_manager.destroy_infrastructure(existing_vpc, "my-vpc") == ["vpc-1"]
    existing_vpc.delete_vpc.assert_called_once_with(VpcId="vpc-1")


def test_destroy_only_looks_for_vpcs_created_by_script(existing_vpc):
    vpc_manager.destroy_infrastructure(existing_vpc, "my-vpc")

    filters = existing_vpc.describe_vpcs.call_args.kwargs["Filters"]
    assert {"Name": "tag:Name", "Values": ["my-vpc"]} in filters
    assert {"Name": "tag:ManagedBy", "Values": ["vpc_manager"]} in filters


def test_destroy_missing_vpc_raises(ec2):
    with pytest.raises(LookupError):
        vpc_manager.destroy_infrastructure(ec2, "missing")
    ec2.delete_vpc.assert_not_called()


# --------------------------------------------------------------------------- CLI


def run_cli(argv, fake_client):
    with patch.object(vpc_manager, "init_client", return_value=fake_client):
        return vpc_manager.main(argv)


def assert_usage_error(argv, ec2):
    with pytest.raises(SystemExit) as error:
        run_cli(argv, ec2)
    assert error.value.code == 2
    ec2.create_vpc.assert_not_called()


def test_cli_requires_action():
    with pytest.raises(SystemExit) as error:
        vpc_manager.main([])
    assert error.value.code == 2


@pytest.mark.parametrize("action", ["create", "destroy"])
def test_cli_requires_vpc_name(action):
    with pytest.raises(SystemExit) as error:
        vpc_manager.main([action])
    assert error.value.code == 2


@pytest.mark.parametrize(
    "extra",
    [
        ["--vpc-cidr", "10.0.0.1/16"],
        ["--public-subnets", "150", "--private-subnets", "51"],
        ["--public-subnets", "0", "--private-subnets", "0"],
        ["--public-subnets", "-1"],
        ["--private-subnets", "many"],
        ["--subnet-prefix", "29"],
        ["--vpc-cidr", "10.0.0.0/20", "--public-subnets", "10", "--private-subnets", "10"],
        ["--az", "us-east-1a", "--az-count", "2"],
        ["--az-count", "0"],
        ["--nat", "--public-subnets", "0", "--private-subnets", "2"],
        ["--nat", "--public-subnets", "2", "--private-subnets", "0"],
    ],
)
def test_cli_rejects_bad_create_args_before_calling_aws(extra, ec2):
    assert_usage_error(["create", "--vpc-name", "x", *extra], ec2)
    ec2.describe_availability_zones.assert_not_called()


def test_cli_200_subnet_limit_message(ec2, capsys):
    assert_usage_error(
        ["create", "--vpc-name", "x", "--public-subnets", "150", "--private-subnets", "51"], ec2
    )
    assert "between 1 and 200" in capsys.readouterr().err


def test_cli_uses_retry_config(ec2):
    with patch.object(vpc_manager, "init_client", return_value=ec2) as init:
        vpc_manager.main(["list"])
    init.assert_called_once_with(None, service="ec2", config=vpc_manager.RETRY_CONFIG)


def test_cli_dry_run_creates_nothing(ec2, capsys):
    argv = ["create", "--vpc-name", "my-vpc", "--public-subnets", "3", "--private-subnets", "2",
            "--nat", "--dry-run"]

    assert run_cli(argv, ec2) == 0

    for method in ("create_vpc", "create_internet_gateway", "create_subnet", "create_route_table",
                   "allocate_address", "create_nat_gateway"):
        getattr(ec2, method).assert_not_called()
    output = capsys.readouterr().out
    assert "Dry run" in output
    assert "3 public, 2 private" in output
    assert "my-vpc-private-2" in output
    assert "10.0.4.0/24" in output
    assert "us-east-1b" in output
    assert "0.0.0.0/0 -> NAT gateway" in output


def test_cli_dry_run_with_az_makes_no_aws_call(ec2, capsys):
    argv = ["create", "--vpc-name", "my-vpc", "--az", "us-east-1c", "--subnet-prefix", "/26",
            "--dry-run"]

    assert run_cli(argv, ec2) == 0

    assert ec2.mock_calls == []
    output = capsys.readouterr().out
    assert "10.0.0.64/26" in output
    assert "us-east-1c" in output


def test_cli_create_prints_ids(ec2, capsys):
    argv = ["create", "--vpc-name", "my-vpc", "--public-subnets", "2", "--private-subnets", "2",
            "--az-count", "1"]

    assert run_cli(argv, ec2) == 0

    output = capsys.readouterr().out
    for text in ("vpc-1", "igw-1", "rtb-public", "subnet-4", "my-vpc-private-2", "2 public, 2 private"):
        assert text in output
    assert "us-east-1b" not in output


def test_cli_create_az_count_too_big(ec2, capsys):
    assert run_cli(["create", "--vpc-name", "my-vpc", "--az-count", "5"], ec2) == 1
    assert "more than the 2 available zones" in capsys.readouterr().err
    ec2.create_vpc.assert_not_called()


def test_cli_create_aws_error_suggests_destroy(ec2, capsys):
    ec2.create_internet_gateway.side_effect = make_client_error("InternetGatewayLimitExceeded")

    assert run_cli(["create", "--vpc-name", "my-vpc"], ec2) == 1
    assert "destroy --vpc-name my-vpc" in capsys.readouterr().err


def test_cli_list(existing_vpc, capsys):
    assert run_cli(["list"], existing_vpc) == 0

    output = capsys.readouterr().out
    assert "VPC my-vpc (vpc-1, 10.0.0.0/16): 1 public, 1 private subnets" in output
    assert "my-vpc-private-1" in output


def test_cli_list_empty(ec2, capsys):
    assert run_cli(["list", "--vpc-name", "nope"], ec2) == 0
    assert "No VPC named 'nope'" in capsys.readouterr().out


def test_cli_destroy_success(with_nat, capsys):
    assert run_cli(["destroy", "--vpc-name", "my-vpc"], with_nat) == 0
    output = capsys.readouterr().out
    assert "destroyed" in output
    assert "nat-1" in output


def test_cli_destroy_not_found(ec2, capsys):
    assert run_cli(["destroy", "--vpc-name", "missing"], ec2) == 1
    assert "No VPC named 'missing'" in capsys.readouterr().err


def test_cli_destroy_dependency_violation(existing_vpc, capsys):
    existing_vpc.delete_vpc.side_effect = make_client_error("DependencyViolation")

    assert run_cli(["destroy", "--vpc-name", "my-vpc"], existing_vpc) == 1
    assert "DependencyViolation" in capsys.readouterr().err


# --------------------------------------------------------------------------- init_client


def test_init_client_passes_config():
    config = Config(retries={"mode": "standard", "max_attempts": 10})
    with patch.object(client_module.boto3, "client") as boto_client:
        client_module.init_client("us-east-1", service="ec2", config=config)
    assert boto_client.call_args.kwargs["config"] is config
