"""Lecture 8 (optional): analyse car photos from myauto.ge with AWS Rekognition.

myauto_manager.py uploads the photos to S3 as myauto/{car_id}/{car_id}_{n}.jpg. Every upload
starts start_processing_media, which sends the image to Rekognition twice:

    DetectLabels - what is in the photo (Car, Wheel, Tire, Sedan, ...)
    DetectText   - text in the photo (license plates, badges, dealer stickers)

and stores both answers as one item in the DynamoDB table rekognitionAnalysesDB. The table key
is imageKey (bucket/key), so uploading the same photo again replaces its item.

Based on the lecturer's lecture_6/project_2/rekognition/handler.py. Deployed by serverless.yml
on its own, so only boto3 (already in the Lambda runtime) is used.
"""

import os
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import unquote_plus

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

IMAGE_EXTENSIONS = {"jpeg", "jpg", "png"}
MAX_LABELS = 15
MIN_CONFIDENCE = 70

# Rekognition answers ThrottlingException / ProvisionedThroughputExceededException when many
# photos are uploaded at once. Adaptive retries wait and try again instead of failing.
RETRY_CONFIG = Config(retries={"mode": "adaptive", "max_attempts": 10})

# Errors that would fail the same way on every retry: save them in the table instead.
PERMANENT_ERRORS = {
    "InvalidImageFormatException",
    "ImageTooLargeException",
    "InvalidS3ObjectException",
}

rekognition = boto3.client("rekognition", config=RETRY_CONFIG)
dynamodb = boto3.resource("dynamodb", config=RETRY_CONFIG)


def image_extension(key):
    """Lower-case extension of an object key: 'myauto/1/Car.JPG' -> 'jpg', 'notes' -> ''."""
    name = key.rsplit("/", 1)[-1]
    if "." not in name:
        return ""
    return name.rsplit(".", 1)[-1].lower()


def car_id_from_key(key):
    """myauto.ge car id of a photo: from its folder (myauto/123/...) or name (123_4.jpg)."""
    parts = key.split("/")
    if len(parts) >= 2 and parts[-2].isdigit():
        return parts[-2]
    first = parts[-1].rsplit(".", 1)[0].split("_")[0]
    return first if first.isdigit() else None


def s3_image(bucket, key):
    return {"S3Object": {"Bucket": bucket, "Name": key}}


# https://docs.aws.amazon.com/rekognition/latest/dg/labels-detect-labels-image.html
def get_image_labels(bucket, key):
    """Labels of an image in S3 (the most confident first, at least MIN_CONFIDENCE %)."""
    return rekognition.detect_labels(
        Image=s3_image(bucket, key), MaxLabels=MAX_LABELS, MinConfidence=MIN_CONFIDENCE
    )


# https://docs.aws.amazon.com/rekognition/latest/dg/text-detecting-text-procedure.html
def get_image_text(bucket, key):
    """Text found in an image in S3 (license plates, badges, ...)."""
    return rekognition.detect_text(Image=s3_image(bucket, key))


def simplify_labels(response):
    """Keep name, confidence, parents and categories; drop the bounding boxes (item size)."""
    return [
        {
            "Name": label["Name"],
            "Confidence": label.get("Confidence", 0.0),
            "Parents": [parent["Name"] for parent in label.get("Parents", [])],
            "Categories": [category["Name"] for category in label.get("Categories", [])],
        }
        for label in response.get("Labels", [])
    ]


def simplify_text(response):
    """Whole lines only. DetectText also returns every single WORD of each line again."""
    return [
        {"Text": detection["DetectedText"], "Confidence": detection.get("Confidence", 0.0)}
        for detection in response.get("TextDetections", [])
        if detection.get("Type") == "LINE"
    ]


def make_item(data):
    """Make Rekognition's answer storable: DynamoDB doesn't accept float, only Decimal."""
    if isinstance(data, dict):
        return {key: make_item(value) for key, value in data.items()}
    if isinstance(data, list):
        return [make_item(value) for value in data]
    if isinstance(data, float):
        return Decimal(str(data))
    return data


def base_item(bucket, key, size=None):
    item = {
        "imageKey": f"{bucket}/{key}",
        "bucket": bucket,
        "key": key,
        "analyzedAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    car_id = car_id_from_key(key)
    if car_id:
        item["carId"] = car_id
    if size is not None:
        item["sizeBytes"] = size
    return item


def put_analysis_in_db(bucket, key, labels_response, text_response, size=None):
    """Save both Rekognition answers for one image as one DynamoDB item and return it."""
    labels = simplify_labels(labels_response)
    item = base_item(bucket, key, size)
    item.update({
        "labels": labels,
        "labelNames": [label["Name"] for label in labels],
        "detectedText": simplify_text(text_response),
        "labelModelVersion": labels_response.get("LabelModelVersion", ""),
        "textModelVersion": text_response.get("TextModelVersion", ""),
    })

    table = dynamodb.Table(os.environ["DYNAMO_DB_TABLE"])
    table.put_item(Item=make_item(item))
    print(f"Saved s3://{bucket}/{key}: {', '.join(item['labelNames'][:5]) or 'no labels'}")
    return item


def put_error_in_db(bucket, key, error_code, size=None):
    """Remember an image Rekognition can't read, so it shows up in the table too."""
    item = base_item(bucket, key, size)
    item["error"] = error_code
    dynamodb.Table(os.environ["DYNAMO_DB_TABLE"]).put_item(Item=make_item(item))
    print(f"Saved error {error_code} for s3://{bucket}/{key}")
    return item


def analyze_image(bucket, key, size=None):
    try:
        labels = get_image_labels(bucket, key)
        text = get_image_text(bucket, key)
    except ClientError as error:
        code = error.response["Error"]["Code"]
        if code in PERMANENT_ERRORS:
            return put_error_in_db(bucket, key, code, size)
        raise
    return put_analysis_in_db(bucket, key, labels, text, size)


# Lambda event


def start_processing_media(event, context):
    """S3 trigger: send every uploaded image to Rekognition and save the answer in DynamoDB.

    If one image fails (e.g. throttling after all retries), the others are still processed,
    then the error is raised so Lambda retries the event (S3 invokes Lambda asynchronously).
    """
    analysed, skipped, failed = [], [], []

    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        # keys arrive URL-encoded ("my photo.jpg" -> "my+photo.jpg"), so decode before using them
        key = unquote_plus(record["s3"]["object"]["key"])
        size = record["s3"]["object"].get("size")

        if image_extension(key) not in IMAGE_EXTENSIONS:
            print(f"Skipped s3://{bucket}/{key}: not a .jpg, .jpeg or .png file")
            skipped.append(key)
            continue

        try:
            analyze_image(bucket, key, size)
            analysed.append(key)
        except Exception as error:  # noqa: BLE001 - keep going, raise after the loop
            print(f"Failed s3://{bucket}/{key}: {error}")
            failed.append(key)

    if failed:
        raise RuntimeError(f"Could not analyse {len(failed)} image(s): {', '.join(failed)}")
    return {"analysed": len(analysed), "skipped": len(skipped)}
