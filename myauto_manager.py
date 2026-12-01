"""Download car photos from myauto.ge, upload them to S3, and read the Rekognition results.

    python myauto_manager.py download --pages 1 --limit 5 --max-photos 3 --zip
    python myauto_manager.py download --manufacturer-id 41 --year-from 2015 --price-to 15000
    python myauto_manager.py upload   --bucket myauto-images-123456789012-dev [--dry-run]
    python myauto_manager.py run      --bucket myauto-images-123456789012-dev --pages 2 --limit 10
    python myauto_manager.py results  [--limit 10] [--car-id 123456]

Lecture 8 (optional). The lecturer's myauto_scrapper.py (aiohttp) was the starting point. This
version uses requests + a thread pool (no new dependency) and argparse sub-commands:

download  reads the myauto.ge listing API page by page (api2.myauto.ge/ka/products), builds the
          photo URLs of every car (static.my.ge/myauto/photos/{photo}/large/{car_id}_{n}.jpg)
          and saves them as downloaded_images/{car_id}/{car_id}_{n}.jpg. The filters are sent
          to the API and are also checked on our side, so they hold even if the API ignores one.
upload    walks the folder recursively and uploads every .jpg / .jpeg / .png to the S3 bucket
          created by serverless/project_4_myauto_rekognition (key: myauto/{car_id}/{file}).
          Every upload triggers the Lambda that sends the image to AWS Rekognition and stores
          the answer in the DynamoDB table rekognitionAnalysesDB.
run       download + upload in one go.
results   shows what Rekognition found (labels and text) from the DynamoDB table.

Fixed compared with the lecturer's script: the photo downloads send the same browser headers as
the API call, the zip keeps the {car_id}/ folders instead of flattening them, already downloaded
or uploaded files are skipped, and a Cloudflare block gets a clear message instead of a crash.

myauto.ge sits behind Cloudflare. If it answers with its "Just a moment..." page (HTTP 403),
the script stops with a message; try again later or from another network. upload works with any
folder of images, so the rest of the service can be tested without downloading.
"""

import argparse
import logging
import mimetypes
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlencode

import requests
from requests.adapters import HTTPAdapter
from boto3.dynamodb.types import TypeDeserializer
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

# Reuse the s3-manager helpers (.env credentials, AWS_SESSION_TOKEN for AWS Academy).
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from s3_manager.buckets import bucket_exists  # noqa: E402
from s3_manager.client import init_client, read_setting  # noqa: E402

logger = logging.getLogger("myauto_manager")

API_URL = "https://api2.myauto.ge/ka/products"
IMAGE_URL = "https://static.my.ge/myauto/photos/{photo}/{size}/{car_id}_{number}.jpg"

# Same query as the lecturer's script; CurrencyID=3 means prices in USD.
BASE_PARAMS = {"TypeID": "0", "ForRent": "", "Mans": "", "CurrencyID": "3", "MileageType": "1"}

# filter name -> myauto.ge API parameter
FILTER_PARAMS = {
    "manufacturer_id": "Mans",
    "year_from": "ProdYearFrom",
    "year_to": "ProdYearTo",
    "price_from": "PriceFrom",
    "price_to": "PriceTo",
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, image/avif, image/webp, */*;q=0.8",
    "Accept-Language": "ka,en-US;q=0.9,en;q=0.8",
    "Referer": "https://www.myauto.ge/",
}

IMAGE_SIZES = ("large", "thumbs")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}

DEFAULT_OUTPUT_DIR = "downloaded_images"
DEFAULT_PREFIX = "myauto/"
DEFAULT_TABLE = "rekognitionAnalysesDB"
DEFAULT_WORKERS = 8
REQUEST_TIMEOUT = 30
CHUNK_SIZE = 64 * 1024

# Many parallel uploads: back off and retry instead of failing on SlowDown / throttling.
RETRY_CONFIG = Config(retries={"mode": "adaptive", "max_attempts": 10})

BLOCKED_HINT = (
    "myauto.ge answered with {reason} instead of JSON. That is usually Cloudflare's bot check "
    "(\"Just a moment...\"). Try again later or from another network, or upload images you "
    "already have with: python myauto_manager.py upload --source-dir <folder>"
)


class MyAutoBlockedError(Exception):
    """myauto.ge answered with an HTML / error page instead of the listing JSON."""


# --- argument types ---------------------------------------------------------------------------


def positive_int(text):
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be 1 or more, got {value}")
    return value


def non_negative_number(text):
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a number") from None
    if value < 0:
        raise argparse.ArgumentTypeError(f"must be 0 or more, got {text}")
    return int(value) if value.is_integer() else value


# --- myauto.ge listing -------------------------------------------------------------------------


def filters_from_args(args):
    """The filters chosen on the command line, e.g. {"manufacturer_id": 41, "year_from": 2015}."""
    return {name: getattr(args, name) for name in FILTER_PARAMS if getattr(args, name) is not None}


def auto_page_n(nth_page, filters=None):
    """URL of one page of the myauto.ge listing API (the lecturer's function, plus filters)."""
    params = dict(BASE_PARAMS)
    for name, value in (filters or {}).items():
        params[FILTER_PARAMS[name]] = str(value)
    params["Page"] = str(nth_page)
    return f"{API_URL}?{urlencode(params)}"


def fetch_page(session, nth_page, filters=None):
    """The cars (dicts) on one listing page. Raises MyAutoBlockedError for a Cloudflare page."""
    url = auto_page_n(nth_page, filters)
    logger.debug("GET %s", url)
    response = session.get(url, timeout=REQUEST_TIMEOUT)

    if response.status_code in (403, 429, 503):
        raise MyAutoBlockedError(BLOCKED_HINT.format(reason=f"HTTP {response.status_code}"))
    response.raise_for_status()
    if "json" not in response.headers.get("Content-Type", ""):
        raise MyAutoBlockedError(BLOCKED_HINT.format(reason="an HTML page"))

    data = response.json().get("data") or {}
    return data.get("items") or []


def in_range(value, low=None, high=None):
    """True if value is between low and high. Unknown values (None, text) are not filtered out."""
    if value is None:
        return True
    try:
        value = float(value)
    except (TypeError, ValueError):
        return True
    if low is not None and value < low:
        return False
    if high is not None and value > high:
        return False
    return True


def filter_items(items, filters=None):
    """Keep only the cars that match the filters (checked again here, the API may ignore some)."""
    filters = filters or {}
    kept = []
    for item in items:
        manufacturer = filters.get("manufacturer_id")
        if manufacturer is not None and item.get("man_id") is not None:
            if str(item["man_id"]) != str(manufacturer):
                continue
        if not in_range(item.get("prod_year"), filters.get("year_from"), filters.get("year_to")):
            continue
        if not in_range(item.get("price_usd"), filters.get("price_from"), filters.get("price_to")):
            continue
        kept.append(item)
    return kept


def collect_cars(session, pages, filters=None, limit=None):
    """Read up to `pages` listing pages and return the matching cars (no duplicates)."""
    cars = []
    seen = set()
    for nth_page in range(1, pages + 1):
        items = fetch_page(session, nth_page, filters)
        if not items:
            logger.info("Page %s is empty, stopping", nth_page)
            break

        for item in filter_items(items, filters):
            if not item.get("car_id") or not item.get("photo") or item["car_id"] in seen:
                continue
            seen.add(item["car_id"])
            cars.append(item)
            if limit and len(cars) >= limit:
                return cars
    return cars


def image_urls(item, size="large", max_photos=None):
    """Photo URLs of one car: {car_id}_1.jpg ... {car_id}_{pic_number}.jpg."""
    count = int(item.get("pic_number") or 0)
    if max_photos:
        count = min(count, max_photos)
    return [
        IMAGE_URL.format(photo=item["photo"], size=size, car_id=item["car_id"], number=number)
        for number in range(1, count + 1)
    ]


# --- downloading -------------------------------------------------------------------------------


def make_session(workers=DEFAULT_WORKERS):
    """A requests session with browser headers and enough connections for the thread pool."""
    session = requests.Session()
    session.headers.update(HEADERS)
    adapter = HTTPAdapter(pool_connections=4, pool_maxsize=max(workers, 10))
    session.mount("https://", adapter)
    return session


def download_image(session, url, save_directory):
    """Save one photo into save_directory. Returns "downloaded" or "skipped" (already there)."""
    save_directory = Path(save_directory)
    save_path = save_directory / url.rsplit("/", 1)[-1]
    if save_path.exists() and save_path.stat().st_size > 0:
        return "skipped"

    with session.get(url, stream=True, timeout=REQUEST_TIMEOUT) as response:
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "")
        if not content_type.startswith("image/"):
            raise ValueError(f"expected an image, got '{content_type or 'no Content-Type'}'")

        save_directory.mkdir(parents=True, exist_ok=True)
        # Write to a .part file first, so a broken download is never mistaken for a finished one.
        part_path = save_path.with_name(save_path.name + ".part")
        with open(part_path, "wb") as file:
            for chunk in response.iter_content(CHUNK_SIZE):
                file.write(chunk)
        part_path.replace(save_path)

    logger.info("Downloaded: %s", save_path)
    return "downloaded"


def download_images(session, output_dir, pages=1, filters=None, limit=None, max_photos=None,
                    size="large", workers=DEFAULT_WORKERS):
    """Download the photos of every matching car into output_dir/{car_id}/. Returns a summary."""
    output_dir = Path(output_dir)
    cars = collect_cars(session, pages, filters, limit)

    jobs = []
    for car in cars:
        folder = output_dir / str(car["car_id"])
        jobs.extend((url, folder) for url in image_urls(car, size, max_photos))

    summary = {"cars": len(cars), "images": len(jobs), "downloaded": 0, "skipped": 0, "failed": []}
    if not jobs:
        return summary

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download_image, session, url, folder): url for url, folder in jobs}
        for future in as_completed(futures):
            url = futures[future]
            try:
                summary[future.result()] += 1
            except (requests.RequestException, OSError, ValueError) as error:
                logger.warning("Failed: %s (%s)", url, error)
                summary["failed"].append((url, str(error)))
    return summary


def zip_directory(directory):
    """Zip the folder next to it (downloaded_images -> downloaded_images.zip), keeping subfolders."""
    directory = Path(directory)
    zip_path = directory.with_name(directory.name + ".zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(directory.rglob("*")):
            if path.is_file() and not path.name.endswith(".part"):
                archive.write(path, arcname=path.relative_to(directory).as_posix())
    return zip_path


# --- uploading ---------------------------------------------------------------------------------


def collect_images(source_dir):
    """Every .jpg / .jpeg / .png under source_dir (all subfolders), hidden files skipped."""
    source_dir = Path(source_dir)
    images = []
    for path in source_dir.rglob("*"):
        relative = path.relative_to(source_dir)
        if any(part.startswith(".") for part in relative.parts):
            continue
        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
            images.append(path)
    return sorted(images)


def s3_key(source_dir, path, prefix=""):
    """S3 key of a local file: prefix + its path inside source_dir, always with "/"."""
    relative = Path(path).relative_to(source_dir).as_posix()
    prefix = prefix.strip("/")
    return f"{prefix}/{relative}" if prefix else relative


def content_type_of(path):
    return mimetypes.guess_type(str(path))[0] or "application/octet-stream"


def object_exists(client, bucket, key):
    try:
        client.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as error:
        if error.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def upload_one(client, path, bucket, key, skip_existing=False, dry_run=False):
    """Upload one image. Returns "uploaded", "skipped" or "planned" (dry run)."""
    if skip_existing and object_exists(client, bucket, key):
        return "skipped"
    if dry_run:
        return "planned"
    client.upload_file(str(path), bucket, key, ExtraArgs={"ContentType": content_type_of(path)})
    logger.info("Uploaded %s to s3://%s/%s", path, bucket, key)
    return "uploaded"


def upload_to_s3(client, local_directory, bucket_name, s3_prefix="", workers=DEFAULT_WORKERS,
                 skip_existing=False, dry_run=False):
    """Upload every image under local_directory (recursively) to the bucket (lecturer's name).

    One failed file doesn't stop the others; failures are listed in the returned summary.
    """
    local_directory = Path(local_directory)
    if not local_directory.is_dir():
        raise ValueError(f"Folder '{local_directory}' does not exist. Run 'download' first.")
    if not bucket_exists(client, bucket_name):
        raise ValueError(
            f"Bucket '{bucket_name}' does not exist. Deploy it first: "
            "cd serverless && npm run deploy:myauto"
        )

    images = collect_images(local_directory)
    summary = {"images": len(images), "uploaded": 0, "skipped": 0, "planned": 0, "failed": []}
    if not images:
        return summary

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {}
        for path in images:
            key = s3_key(local_directory, path, s3_prefix)
            future = pool.submit(upload_one, client, path, bucket_name, key, skip_existing, dry_run)
            futures[future] = key
        for future in as_completed(futures):
            key = futures[future]
            try:
                summary[future.result()] += 1
                if dry_run:
                    print(f"  would upload s3://{bucket_name}/{key}")
            except (ClientError, BotoCoreError, OSError) as error:
                logger.warning("Failed to upload %s (%s)", key, error)
                summary["failed"].append((key, str(error)))
    return summary


# --- results -----------------------------------------------------------------------------------


def scan_analyses(dynamodb, table, limit=10, car_id=None):
    """Up to `limit` items from the Rekognition results table, as plain Python values."""
    deserializer = TypeDeserializer()
    params = {"TableName": table}
    if car_id:
        params["FilterExpression"] = "carId = :car"
        params["ExpressionAttributeValues"] = {":car": {"S": str(car_id)}}

    items = []
    for page in dynamodb.get_paginator("scan").paginate(**params):
        for raw in page.get("Items", []):
            items.append({key: deserializer.deserialize(value) for key, value in raw.items()})
            if len(items) >= limit:
                return items
    return items


def format_analysis(item, top=5):
    """A few readable lines for one analysed image."""
    lines = [item.get("imageKey", "?")]
    if item.get("error"):
        lines.append(f"  error:  {item['error']}")
        return lines

    labels = [
        f"{label['Name']} {float(label.get('Confidence', 0)):.1f}%"
        for label in item.get("labels", [])[:top]
    ]
    texts = [text["Text"] for text in item.get("detectedText", [])[:top]]
    lines.append(f"  car:    {item.get('carId', '-')}")
    lines.append(f"  labels: {', '.join(labels) or '-'}")
    lines.append(f"  text:   {', '.join(texts) or '-'}")
    return lines


# --- command line ------------------------------------------------------------------------------


def build_parser():
    parser = argparse.ArgumentParser(
        prog="myauto_manager.py",
        description="Download myauto.ge car photos, upload them to S3 (-> Lambda -> Rekognition "
        "-> DynamoDB) and show the results.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug logs")
    parser.add_argument("--region", help="AWS region (default: AWS_REGION or us-east-1)")

    workers = argparse.ArgumentParser(add_help=False)
    workers.add_argument(
        "--workers", type=positive_int, default=DEFAULT_WORKERS,
        help=f"parallel downloads / uploads (default: {DEFAULT_WORKERS})",
    )

    download = argparse.ArgumentParser(add_help=False)
    group = download.add_argument_group("download options")
    group.add_argument("--pages", type=positive_int, default=1,
                       help="listing pages to read, about 15 cars each (default: 1)")
    group.add_argument("--limit", type=positive_int, help="stop after this many cars")
    group.add_argument("--max-photos", type=positive_int, help="at most this many photos per car")
    group.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR,
                       help=f"where to save the photos (default: {DEFAULT_OUTPUT_DIR})")
    group.add_argument("--size", choices=IMAGE_SIZES, default="large",
                       help="photo size on static.my.ge (default: large)")
    group.add_argument("--zip", action="store_true", help="also create <output-dir>.zip")
    group.add_argument("--manufacturer-id", type=positive_int,
                       help="only this manufacturer (myauto.ge 'Mans' id, e.g. 41)")
    group.add_argument("--year-from", type=positive_int, help="production year from")
    group.add_argument("--year-to", type=positive_int, help="production year to")
    group.add_argument("--price-from", type=non_negative_number, help="price from, USD")
    group.add_argument("--price-to", type=non_negative_number, help="price to, USD")

    upload = argparse.ArgumentParser(add_help=False)
    group = upload.add_argument_group("upload options")
    group.add_argument("--bucket", help="S3 bucket (default: MYAUTO_BUCKET from the environment)")
    group.add_argument("--prefix", default=DEFAULT_PREFIX,
                       help=f"S3 key prefix (default: {DEFAULT_PREFIX})")
    group.add_argument("--skip-existing", action="store_true",
                       help="don't upload files whose key is already in the bucket")
    group.add_argument("--dry-run", action="store_true",
                       help="only list what would be uploaded")

    actions = parser.add_subparsers(
        dest="action", required=True, metavar="{download,upload,run,results}"
    )
    actions.add_parser("download", parents=[download, workers],
                       help="download car photos from myauto.ge")

    upload_action = actions.add_parser("upload", parents=[upload, workers],
                                       help="upload a folder of images to S3 (recursively)")
    upload_action.add_argument("--source-dir", default=DEFAULT_OUTPUT_DIR,
                               help=f"folder to upload (default: {DEFAULT_OUTPUT_DIR})")

    actions.add_parser("run", parents=[download, upload, workers],
                       help="download, then upload the downloaded folder")

    results = actions.add_parser("results", help="show the Rekognition results from DynamoDB")
    results.add_argument("--table", default=DEFAULT_TABLE,
                         help=f"DynamoDB table (default: {DEFAULT_TABLE})")
    results.add_argument("--limit", type=positive_int, default=10,
                         help="how many images to show (default: 10)")
    results.add_argument("--car-id", help="only the photos of this car")
    return parser


def check_args(parser, args):
    """Checks argparse can't do on its own. Runs before any request is sent."""
    if args.action in ("download", "run"):
        for low, high in (("year_from", "year_to"), ("price_from", "price_to")):
            if getattr(args, low) is not None and getattr(args, high) is not None:
                if getattr(args, low) > getattr(args, high):
                    parser.error(f"--{low.replace('_', '-')} is bigger than --{high.replace('_', '-')}")
    if args.action in ("upload", "run"):
        args.bucket = args.bucket or read_setting("MYAUTO_BUCKET")
        if not args.bucket:
            parser.error("--bucket is required (or set MYAUTO_BUCKET in .env)")


def run_download(args, session=None):
    session = session or make_session(args.workers)
    filters = filters_from_args(args)
    if filters:
        print(f"Filters: {filters}")

    summary = download_images(
        session, args.output_dir, pages=args.pages, filters=filters, limit=args.limit,
        max_photos=args.max_photos, size=args.size, workers=args.workers,
    )
    print(
        f"Cars: {summary['cars']}, photos: {summary['images']} "
        f"(downloaded {summary['downloaded']}, already there {summary['skipped']}, "
        f"failed {len(summary['failed'])}) -> {args.output_dir}/"
    )
    if not summary["cars"]:
        print("No cars matched. Try more --pages or wider filters.")

    if args.zip and Path(args.output_dir).is_dir():
        zip_path = zip_directory(args.output_dir)
        print(f"ZIP: {zip_path} ({zip_path.stat().st_size / (1024 * 1024):.2f} MB)")

    nothing_worked = summary["failed"] and not (summary["downloaded"] or summary["skipped"])
    return 1 if nothing_worked else 0


def run_upload(args, client=None, source_dir=None):
    client = client or init_client(args.region, config=RETRY_CONFIG)
    source_dir = source_dir or args.source_dir

    summary = upload_to_s3(
        client, source_dir, args.bucket, args.prefix, workers=args.workers,
        skip_existing=args.skip_existing, dry_run=args.dry_run,
    )
    done = f"would upload {summary['planned']}" if args.dry_run else f"uploaded {summary['uploaded']}"
    print(
        f"Images: {summary['images']} in {source_dir}/ ({done}, already in bucket "
        f"{summary['skipped']}, failed {len(summary['failed'])}) -> s3://{args.bucket}/{args.prefix}"
    )
    if summary["uploaded"]:
        print("Each upload starts the Lambda. See the results with: python myauto_manager.py results")
    for key, error in summary["failed"]:
        print(f"  failed: {key}: {error}", file=sys.stderr)
    return 1 if summary["failed"] else 0


def run_results(args, dynamodb=None):
    dynamodb = dynamodb or init_client(args.region, service="dynamodb")
    items = scan_analyses(dynamodb, args.table, args.limit, args.car_id)
    if not items:
        print(f"No results in {args.table} yet. Upload images first (the Lambda needs a few seconds).")
        return 0
    for item in items:
        print("\n".join(format_analysis(item)))
    print(f"\n{len(items)} image(s) shown from {args.table}")
    return 0


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(message)s",
    )
    check_args(parser, args)

    try:
        if args.action == "download":
            return run_download(args)
        if args.action == "upload":
            return run_upload(args)
        if args.action == "run":
            code = run_download(args)
            if code:
                return code
            return run_upload(args, source_dir=args.output_dir)
        return run_results(args)
    except MyAutoBlockedError as error:
        print(error, file=sys.stderr)
        return 1
    except requests.RequestException as error:
        print(f"Network error talking to myauto.ge: {error}", file=sys.stderr)
        return 1
    except NoCredentialsError:
        print("No AWS credentials found. Set them in .env (see README).", file=sys.stderr)
        return 1
    except ClientError as error:
        details = error.response.get("Error", {})
        print(f"AWS error: {details.get('Code')}: {details.get('Message')}", file=sys.stderr)
        return 1
    except BotoCoreError as error:
        print(f"AWS connection error: {error}", file=sys.stderr)
        return 1
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
