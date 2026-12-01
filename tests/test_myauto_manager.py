"""Tests for myauto_manager.py with a fake HTTP session and fake AWS clients (no network)."""

import zipfile
from unittest.mock import MagicMock

import pytest

import myauto_manager
from tests.conftest import make_client_error

BUCKET = "myauto-images-123456789012-dev"


class FakeResponse:
    def __init__(self, status=200, content_type="application/json", payload=None, body=b""):
        self.status_code = status
        self.headers = {"Content-Type": content_type}
        self._payload = payload
        self._body = body

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise myauto_manager.requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size):
        for start in range(0, len(self._body), chunk_size):
            yield self._body[start:start + chunk_size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeSession:
    """Answers listing pages from `pages` (page number -> items) and every photo with JPEG bytes."""

    def __init__(self, pages=None, listing_response=None, image_type="image/jpeg"):
        self.pages = pages or {}
        self.listing_response = listing_response
        self.image_type = image_type
        self.urls = []

    def get(self, url, timeout=None, stream=False):
        self.urls.append(url)
        if url.startswith(myauto_manager.API_URL):
            if self.listing_response:
                return self.listing_response
            page = int(url.rsplit("Page=", 1)[1])
            return FakeResponse(payload={"data": {"items": self.pages.get(page, [])}})
        return FakeResponse(content_type=self.image_type, body=b"\xff\xd8\xff fake jpeg")


def car(car_id, pics=2, man_id=41, year=2018, price=12000, photo="abc"):
    return {
        "car_id": car_id, "photo": photo, "pic_number": pics,
        "man_id": man_id, "prod_year": year, "price_usd": price,
    }


@pytest.fixture(autouse=True)
def no_env_bucket(monkeypatch):
    """Don't let a MYAUTO_BUCKET in the developer's .env change what the tests see."""
    monkeypatch.setattr(myauto_manager, "read_setting", lambda name: None)


# --- listing -----------------------------------------------------------------------------------


def test_auto_page_n_keeps_the_lecturers_query():
    url = myauto_manager.auto_page_n(1)
    assert url.startswith("https://api2.myauto.ge/ka/products?")
    assert "TypeID=0&ForRent=&Mans=&CurrencyID=3&MileageType=1&Page=1" in url


def test_auto_page_n_adds_the_filters():
    url = myauto_manager.auto_page_n(
        2, {"manufacturer_id": 41, "year_from": 2015, "year_to": 2020, "price_to": 15000}
    )
    assert "Mans=41" in url
    assert "ProdYearFrom=2015" in url
    assert "ProdYearTo=2020" in url
    assert "PriceTo=15000" in url
    assert url.endswith("Page=2")


def test_filter_items_checks_every_filter_again():
    items = [
        car(1, man_id=41, year=2018, price=12000),
        car(2, man_id=99),
        car(3, year=2010),
        car(4, price=30000),
        {"car_id": 5, "photo": "x", "pic_number": 1},  # no man_id / year / price: kept
    ]
    filters = {"manufacturer_id": 41, "year_from": 2015, "price_to": 20000}
    kept = myauto_manager.filter_items(items, filters)
    assert [item["car_id"] for item in kept] == [1, 5]


def test_image_urls_builds_one_url_per_photo():
    urls = myauto_manager.image_urls(car(77, pics=3, photo="p1"))
    assert urls == [
        "https://static.my.ge/myauto/photos/p1/large/77_1.jpg",
        "https://static.my.ge/myauto/photos/p1/large/77_2.jpg",
        "https://static.my.ge/myauto/photos/p1/large/77_3.jpg",
    ]


def test_image_urls_max_photos_and_size():
    urls = myauto_manager.image_urls(car(77, pics=10), size="thumbs", max_photos=2)
    assert len(urls) == 2
    assert "/thumbs/" in urls[0]


@pytest.mark.parametrize(
    "response",
    [
        FakeResponse(status=403, content_type="text/html"),
        FakeResponse(status=200, content_type="text/html; charset=UTF-8"),
    ],
)
def test_fetch_page_detects_cloudflare(response):
    session = FakeSession(listing_response=response)
    with pytest.raises(myauto_manager.MyAutoBlockedError, match="Cloudflare"):
        myauto_manager.fetch_page(session, 1)


def test_collect_cars_limit_dedupe_and_stop_on_empty_page():
    session = FakeSession(pages={
        1: [car(1), car(2), {"car_id": 3, "photo": "", "pic_number": 2}],
        2: [car(2), car(4)],
        3: [],
        4: [car(9)],
    })
    cars = myauto_manager.collect_cars(session, pages=5)
    assert [item["car_id"] for item in cars] == [1, 2, 4]  # 3 has no photo, 2 only once
    assert not any("Page=4" in url for url in session.urls)  # stopped at the empty page 3

    limited = myauto_manager.collect_cars(FakeSession(pages={1: [car(1), car(2)]}), 1, limit=1)
    assert [item["car_id"] for item in limited] == [1]


# --- downloading -------------------------------------------------------------------------------


def test_download_images_saves_one_folder_per_car_and_skips_existing(tmp_path):
    session = FakeSession(pages={1: [car(10, pics=2), car(20, pics=1)]})
    summary = myauto_manager.download_images(session, tmp_path / "out", workers=2)

    assert summary["cars"] == 2
    assert summary["downloaded"] == 3
    assert (tmp_path / "out" / "10" / "10_1.jpg").read_bytes().startswith(b"\xff\xd8")
    assert (tmp_path / "out" / "10" / "10_2.jpg").exists()
    assert (tmp_path / "out" / "20" / "20_1.jpg").exists()

    again = myauto_manager.download_images(session, tmp_path / "out", workers=2)
    assert again["downloaded"] == 0
    assert again["skipped"] == 3


def test_download_image_rejects_html_and_leaves_no_file(tmp_path):
    session = FakeSession(image_type="text/html")
    with pytest.raises(ValueError, match="expected an image"):
        myauto_manager.download_image(session, "https://static.my.ge/x/large/1_1.jpg", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_download_images_records_failures(tmp_path):
    session = FakeSession(pages={1: [car(10, pics=1)]}, image_type="text/html")
    summary = myauto_manager.download_images(session, tmp_path / "out")
    assert summary["downloaded"] == 0
    assert len(summary["failed"]) == 1


def test_zip_directory_keeps_the_car_folders(tmp_path):
    (tmp_path / "imgs" / "10").mkdir(parents=True)
    (tmp_path / "imgs" / "10" / "10_1.jpg").write_bytes(b"a")
    (tmp_path / "imgs" / "20").mkdir()
    (tmp_path / "imgs" / "20" / "20_1.jpg").write_bytes(b"b")

    zip_path = myauto_manager.zip_directory(tmp_path / "imgs")

    assert zip_path == tmp_path / "imgs.zip"
    with zipfile.ZipFile(zip_path) as archive:
        assert sorted(archive.namelist()) == ["10/10_1.jpg", "20/20_1.jpg"]


# --- uploading ---------------------------------------------------------------------------------


@pytest.fixture
def image_tree(tmp_path):
    root = tmp_path / "downloaded_images"
    (root / "10").mkdir(parents=True)
    (root / "10" / "10_1.jpg").write_bytes(b"a")
    (root / "10" / "10_2.JPEG").write_bytes(b"b")
    (root / "20" / "deep").mkdir(parents=True)
    (root / "20" / "deep" / "20_1.png").write_bytes(b"c")
    (root / "20" / "notes.txt").write_text("not an image")
    (root / ".hidden").mkdir()
    (root / ".hidden" / "x.jpg").write_bytes(b"d")
    return root


def test_collect_images_is_recursive_and_filters(image_tree):
    found = [p.relative_to(image_tree).as_posix() for p in myauto_manager.collect_images(image_tree)]
    assert found == ["10/10_1.jpg", "10/10_2.JPEG", "20/deep/20_1.png"]


@pytest.mark.parametrize(
    "prefix, expected",
    [("myauto/", "myauto/10/10_1.jpg"), ("/a/b/", "a/b/10/10_1.jpg"), ("", "10/10_1.jpg")],
)
def test_s3_key(image_tree, prefix, expected):
    assert myauto_manager.s3_key(image_tree, image_tree / "10" / "10_1.jpg", prefix) == expected


def test_upload_to_s3_uploads_every_image_with_its_content_type(client, image_tree):
    summary = myauto_manager.upload_to_s3(client, image_tree, BUCKET, "myauto/", workers=2)

    assert summary["uploaded"] == 3
    calls = {c.args[2]: c.kwargs["ExtraArgs"]["ContentType"] for c in client.upload_file.call_args_list}
    assert calls == {
        "myauto/10/10_1.jpg": "image/jpeg",
        "myauto/10/10_2.JPEG": "image/jpeg",
        "myauto/20/deep/20_1.png": "image/png",
    }
    client.head_bucket.assert_called_once_with(Bucket=BUCKET)


def test_upload_to_s3_needs_the_bucket(client, image_tree):
    client.head_bucket.side_effect = make_client_error("404")
    with pytest.raises(ValueError, match="deploy:myauto"):
        myauto_manager.upload_to_s3(client, image_tree, BUCKET)
    client.upload_file.assert_not_called()


def test_upload_to_s3_needs_the_folder(client, tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        myauto_manager.upload_to_s3(client, tmp_path / "missing", BUCKET)


def test_upload_to_s3_skip_existing(client, image_tree):
    def head_object(Bucket, Key):
        if Key != "myauto/10/10_1.jpg":
            raise make_client_error("404")
        return {}

    client.head_object.side_effect = head_object
    summary = myauto_manager.upload_to_s3(client, image_tree, BUCKET, "myauto", skip_existing=True)

    assert summary["skipped"] == 1
    assert summary["uploaded"] == 2
    assert "myauto/10/10_1.jpg" not in [c.args[2] for c in client.upload_file.call_args_list]


def test_upload_to_s3_dry_run_uploads_nothing(client, image_tree, capsys):
    summary = myauto_manager.upload_to_s3(client, image_tree, BUCKET, "myauto/", dry_run=True)
    assert summary["planned"] == 3
    client.upload_file.assert_not_called()
    assert f"would upload s3://{BUCKET}/myauto/10/10_1.jpg" in capsys.readouterr().out


def test_upload_to_s3_keeps_going_after_a_failure(client, image_tree):
    def upload_file(path, bucket, key, ExtraArgs):
        if key.endswith("10_1.jpg"):
            raise make_client_error("AccessDenied")

    client.upload_file.side_effect = upload_file
    summary = myauto_manager.upload_to_s3(client, image_tree, BUCKET, "myauto/")
    assert summary["uploaded"] == 2
    assert [key for key, _ in summary["failed"]] == ["myauto/10/10_1.jpg"]


# --- results -----------------------------------------------------------------------------------


def dynamo_item(key, car_id="10"):
    return {
        "imageKey": {"S": f"{BUCKET}/{key}"},
        "carId": {"S": car_id},
        "labels": {"L": [{"M": {"Name": {"S": "Car"}, "Confidence": {"N": "99.5"}}}]},
        "detectedText": {"L": [{"M": {"Text": {"S": "AA-123-BB"}, "Confidence": {"N": "97"}}}]},
    }


def test_scan_analyses_deserializes_and_limits():
    dynamodb = MagicMock()
    dynamodb.get_paginator.return_value.paginate.return_value = [
        {"Items": [dynamo_item("a.jpg"), dynamo_item("b.jpg")]},
        {"Items": [dynamo_item("c.jpg")]},
    ]
    items = myauto_manager.scan_analyses(dynamodb, "rekognitionAnalysesDB", limit=2, car_id="10")

    assert [item["imageKey"] for item in items] == [f"{BUCKET}/a.jpg", f"{BUCKET}/b.jpg"]
    assert items[0]["labels"][0]["Name"] == "Car"
    params = dynamodb.get_paginator.return_value.paginate.call_args.kwargs
    assert params["TableName"] == "rekognitionAnalysesDB"
    assert params["ExpressionAttributeValues"] == {":car": {"S": "10"}}


def test_format_analysis():
    lines = myauto_manager.format_analysis({
        "imageKey": "b/k.jpg", "carId": "10",
        "labels": [{"Name": "Car", "Confidence": 99.54}],
        "detectedText": [{"Text": "AA-123-BB"}],
    })
    assert lines == ["b/k.jpg", "  car:    10", "  labels: Car 99.5%", "  text:   AA-123-BB"]
    assert "InvalidImageFormatException" in myauto_manager.format_analysis(
        {"imageKey": "x", "error": "InvalidImageFormatException"}
    )[1]


# --- command line ------------------------------------------------------------------------------


def test_parser_defaults():
    args = myauto_manager.build_parser().parse_args(["download"])
    assert (args.pages, args.output_dir, args.size, args.workers) == (1, "downloaded_images", "large", 8)
    assert args.limit is None and args.zip is False

    run = myauto_manager.build_parser().parse_args(["run", "--bucket", BUCKET, "--pages", "2"])
    assert (run.bucket, run.pages, run.prefix) == (BUCKET, 2, "myauto/")


@pytest.mark.parametrize("argv", [["download", "--pages", "0"], ["download", "--size", "huge"]])
def test_parser_rejects_bad_values(argv):
    with pytest.raises(SystemExit):
        myauto_manager.build_parser().parse_args(argv)


def test_main_upload_needs_a_bucket(capsys):
    with pytest.raises(SystemExit):
        myauto_manager.main(["upload"])
    assert "--bucket is required" in capsys.readouterr().err


def test_main_bucket_from_environment(monkeypatch, image_tree):
    monkeypatch.setattr(myauto_manager, "read_setting", lambda name: BUCKET)
    fake_s3 = MagicMock()
    monkeypatch.setattr(myauto_manager, "init_client", lambda *a, **k: fake_s3)

    code = myauto_manager.main(["upload", "--source-dir", str(image_tree)])

    assert code == 0
    assert fake_s3.upload_file.call_count == 3
    assert {c.args[1] for c in fake_s3.upload_file.call_args_list} == {BUCKET}


def test_main_rejects_reversed_year_range():
    with pytest.raises(SystemExit):
        myauto_manager.main(["download", "--year-from", "2020", "--year-to", "2010"])


def test_main_reports_cloudflare_block(monkeypatch, capsys, tmp_path):
    blocked = FakeSession(listing_response=FakeResponse(status=403, content_type="text/html"))
    monkeypatch.setattr(myauto_manager, "make_session", lambda workers: blocked)

    code = myauto_manager.main(["download", "--output-dir", str(tmp_path / "out")])

    assert code == 1
    assert "Cloudflare" in capsys.readouterr().err


def test_main_run_downloads_then_uploads(monkeypatch, tmp_path):
    session = FakeSession(pages={1: [car(10, pics=2)]})
    monkeypatch.setattr(myauto_manager, "make_session", lambda workers: session)
    fake_s3 = MagicMock()
    monkeypatch.setattr(myauto_manager, "init_client", lambda *a, **k: fake_s3)
    out = tmp_path / "out"

    code = myauto_manager.main(["run", "--bucket", BUCKET, "--output-dir", str(out), "--zip"])

    assert code == 0
    assert sorted(c.args[2] for c in fake_s3.upload_file.call_args_list) == [
        "myauto/10/10_1.jpg", "myauto/10/10_2.jpg",
    ]
    assert (tmp_path / "out.zip").exists()


def test_main_aws_error_exits_1(monkeypatch, capsys, image_tree):
    fake_s3 = MagicMock()
    fake_s3.head_bucket.side_effect = make_client_error("403")
    monkeypatch.setattr(myauto_manager, "init_client", lambda *a, **k: fake_s3)

    code = myauto_manager.main(["upload", "--bucket", BUCKET, "--source-dir", str(image_tree)])

    assert code == 1
    assert "AWS error: 403" in capsys.readouterr().err
