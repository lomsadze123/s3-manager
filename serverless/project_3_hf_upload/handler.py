"""Lecture 8: upload an image from a form, send it to Hugging Face, keep the image and the result.

    browser --(POST /, JSON with a base64 image)--> API Gateway --> lambda_handler
        lambda_handler --> S3        (the image, uploads/<id>/<file name>)
                       --> Hugging Face Inference API (the chosen model)
                           or API Ninjas object detection (works without Hugging Face credits)
                       --> DynamoDB  (the model's answer + where the image is)

show_form (GET /) returns the upload page itself, so the page always posts to the API it came from.

Based on the lecturer's lecture_8/lambda_function.py (query_huggingface, query_api_ninjas,
query_image, save_to_dynamodb, lambda_handler). There the Lambda is triggered by an S3 upload and
the provider is fixed by the PROVIDER variable; here the form triggers it through API Gateway, the
user picks the model, and the Lambda does the S3 upload. Only boto3 and urllib3 are used, both
already in the Lambda Python runtime, so serverless.yml needs no requirements.txt.
"""

import base64
import binascii
import json
import os
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import boto3
import urllib3
from botocore.exceptions import ClientError

DYNAMODB_TABLE = os.environ.get("DYNAMO_DB_TABLE", "")
UPLOAD_BUCKET = os.environ.get("UPLOAD_BUCKET", "")
HF_API_TOKEN = os.environ.get("HF_API_TOKEN", "")
HF_API_BASE_URL = "https://router.huggingface.co/hf-inference/models/"
API_NINJAS_KEY = os.environ.get("API_NINJAS_KEY", "")
API_NINJAS_URL = "https://api.api-ninjas.com/v1/objectdetection"
REQUEST_TIMEOUT_SECONDS = 25  # API Gateway gives up after 29 s

STATIC_DIR = Path(__file__).resolve().parent / "static-web"
CONFIG_SCRIPT_TAG = '<script src="js/config.js"></script>'
UPLOAD_SCRIPT_TAG = '<script src="js/upload.js"></script>'
STYLE_LINK_TAG = '<link rel="stylesheet" href="css/style.css" />'

HUGGING_FACE = "Hugging Face"
API_NINJAS = "API Ninjas"

# The Hugging Face models the form offers. Add a model here to offer it.
HF_MODELS = {
    "facebook/detr-resnet-50": "Object detection (DETR ResNet-50)",
    "google/vit-base-patch16-224": "Image classification (ViT base)",
    "microsoft/resnet-50": "Image classification (ResNet-50)",
    "Falconsai/nsfw_image_detection": "Safe / NSFW check",
}

# Not a Hugging Face model: the lecturer's other provider, for when the free Hugging Face
# credits are used up (HTTP 402).
API_NINJAS_MODEL = "api-ninjas/objectdetection"

# Everything the dropdown shows. The page's dropdown is built from this dict and the Lambda refuses
# any other model, so the two can never drift apart.
MODELS = {
    **HF_MODELS,
    API_NINJAS_MODEL: "Object detection (API Ninjas, no Hugging Face credits needed)",
}

# The browser sends base64, which is 4/3 the size of the file, and a synchronous Lambda call is
# limited to 6 MB, so 4 MB of image is the most that fits.
MAX_IMAGE_BYTES = 4 * 1024 * 1024

# First bytes ("magic numbers") of the image types we accept. python-magic needs libmagic, which
# the Lambda runtime does not have, so the check is done by hand.
IMAGE_SIGNATURES = {
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/gif": (b"GIF87a", b"GIF89a"),
}

s3 = boto3.client("s3")
dynamodb = boto3.resource("dynamodb")
http = urllib3.PoolManager()


def response(status_code, body, content_type="application/json"):
    """Build the reply API Gateway expects from a Lambda proxy integration."""
    if not isinstance(body, str):
        body = json.dumps(body, default=str)
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": content_type,
            "Access-Control-Allow-Origin": "*",
        },
        "body": body,
    }


def read_body(event):
    """Return the JSON body of the request as a dict, or None if it is not a JSON object."""
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8")
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def detect_image_type(raw):
    """The MIME type of the image from its first bytes, or None if it is not a supported image."""
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    for mime_type, signatures in IMAGE_SIGNATURES.items():
        if raw.startswith(signatures):
            return mime_type
    return None


def decode_image(value):
    """The image bytes from a base64 string; a data URL prefix (data:image/png;base64,) is allowed."""
    if not isinstance(value, str) or not value.strip():
        return None
    if value.startswith("data:"):
        value = value.split(",", 1)[-1]
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None


def validate_request(data):
    """Check the request and return (errors, image bytes, image MIME type)."""
    errors = []
    model = data.get("model")
    if not isinstance(model, str) or model not in MODELS:
        errors.append(f"Unknown model {model!r}; pick one of: {', '.join(MODELS)}")

    raw = decode_image(data.get("image"))
    if raw is None:
        errors.append("'image' must be a base64 encoded image")
        return errors, None, None
    if len(raw) > MAX_IMAGE_BYTES:
        errors.append(f"The image is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB")
    mime_type = detect_image_type(raw)
    if mime_type is None:
        errors.append("The file is not a JPEG, PNG, GIF or WEBP image")
    return errors, raw, mime_type


def provider_of(model):
    """Which service runs this model."""
    return API_NINJAS if model == API_NINJAS_MODEL else HUGGING_FACE


def missing_credentials(model):
    """An error text when the key for this model's provider is not configured, else None."""
    if provider_of(model) == API_NINJAS and not API_NINJAS_KEY:
        return "The server has no API Ninjas key configured (API_NINJAS_KEY)"
    if provider_of(model) == HUGGING_FACE and not HF_API_TOKEN:
        return "The server has no Hugging Face token configured (HF_API_TOKEN)"
    return None


def safe_file_name(name):
    """A file name that is safe to use in an S3 key: only letters, digits, dot, dash, underscore."""
    name = Path(str(name or "")).name  # drop any folders, like ../../
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return name[:100] or "image"


def upload_to_s3(raw, file_name, content_type, item_id):
    """Save the image to the upload bucket and return its key."""
    key = f"uploads/{item_id}/{safe_file_name(file_name)}"
    s3.put_object(Bucket=UPLOAD_BUCKET, Key=key, Body=raw, ContentType=content_type)
    return key


def read_answer(http_response):
    """(HTTP status, parsed JSON) of an API answer, or the plain text when it is not JSON."""
    text = http_response.data.decode("utf-8", errors="replace")
    try:
        result = json.loads(text)
    except json.JSONDecodeError:
        result = text
    return http_response.status, result


def query_huggingface(raw, model, content_type):
    """Send the image bytes to a Hugging Face model and return (HTTP status, decoded answer).

    Answer, for example: [{"label": "tabby, tabby cat", "score": 0.93}, ...]
    """
    hf_response = http.request(
        "POST",
        HF_API_BASE_URL + model,
        body=raw,
        headers={
            "Authorization": f"Bearer {HF_API_TOKEN}",
            "Content-Type": content_type,
        },
        timeout=urllib3.Timeout(total=REQUEST_TIMEOUT_SECONDS),
        retries=False,
    )
    print(f"Hugging Face {model} answered {hf_response.status}")
    return read_answer(hf_response)


def query_api_ninjas(raw, content_type):
    """Send the image to API Ninjas object detection (multipart field "image").

    Answer: [{"label": "dog", "confidence": "0.97", "bounding_box": {"x1", "y1", "x2", "y2"}}, ...]
    """
    extension = content_type.split("/")[-1]
    ninjas_response = http.request(
        "POST",
        API_NINJAS_URL,
        headers={"X-Api-Key": API_NINJAS_KEY},
        fields={"image": (f"image.{extension}", raw, content_type)},
        timeout=urllib3.Timeout(total=REQUEST_TIMEOUT_SECONDS),
        retries=False,
    )
    print(f"API Ninjas answered {ninjas_response.status}")
    return read_answer(ninjas_response)


def query_image(raw, model, content_type):
    """Send the image to the provider of the chosen model (the lecturer's query_image router)."""
    if provider_of(model) == API_NINJAS:
        return query_api_ninjas(raw, content_type)
    return query_huggingface(raw, model, content_type)


def error_message(provider, status):
    """The message the page shows when the model's provider answered with an error."""
    if provider == HUGGING_FACE and status == 402:
        return (
            "Hugging Face credits are used up (402). Pick the API Ninjas model, "
            "or wait for the monthly reset of the free credits"
        )
    return f"{provider} returned an error ({status})"


def to_dynamodb_value(value):
    """DynamoDB does not accept float, so turn floats into Decimal (the lecturer's parse_float trick)."""
    return json.loads(json.dumps(value), parse_float=Decimal)


def save_to_dynamodb(item_id, model, image_key, file_name, content_type, provider_status, result):
    """Save the model's answer and the image location as one DynamoDB item; return the item."""
    timestamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    item = {
        "id": item_id,
        "model": model,
        "provider": provider_of(model),
        "bucket": UPLOAD_BUCKET,
        "imageKey": image_key,
        "fileName": safe_file_name(file_name),
        "contentType": content_type,
        "status": "ok" if provider_status == 200 else "error",
        "providerStatus": provider_status,
        "result": to_dynamodb_value(result),
        "resultRaw": json.dumps(result),
        "createdAt": timestamp,
        "updatedAt": timestamp,
    }
    dynamodb.Table(DYNAMODB_TABLE).put_item(Item=item)
    return item


def lambda_handler(event, context):
    """POST / : check the image, save it to S3, ask the model, save the answer to DynamoDB."""
    data = read_body(event)
    if data is None:
        return response(400, {"message": "The request body must be a JSON object"})

    errors, raw, mime_type = validate_request(data)
    if errors:
        return response(400, {"message": "Invalid upload", "errors": errors})

    model = data["model"]
    provider = provider_of(model)
    missing = missing_credentials(model)
    if missing:
        print(missing)
        return response(500, {"message": missing})

    file_name = data.get("fileName") or "image"
    item_id = str(uuid.uuid4())

    try:
        image_key = upload_to_s3(raw, file_name, mime_type, item_id)
    except ClientError as error:
        print(f"S3 error: {error.response['Error']['Message']}")
        return response(500, {"message": "Could not save the image"})

    try:
        provider_status, result = query_image(raw, model, mime_type)
    except urllib3.exceptions.HTTPError as error:
        print(f"{provider} request failed: {error}")
        provider_status = 504
        result = {"error": f"Could not reach {provider} or it did not answer in time"}

    try:
        item = save_to_dynamodb(
            item_id, model, image_key, file_name, mime_type, provider_status, result
        )
    except ClientError as error:
        print(f"DynamoDB error: {error.response['Error']['Message']}")
        return response(500, {"message": "Could not save the result", "id": item_id})

    print(f"Saved {item_id}: s3://{UPLOAD_BUCKET}/{image_key}, {model}, status {item['status']}")
    body = {
        "id": item_id,
        "model": model,
        "provider": provider,
        "imageKey": image_key,
        "result": result,
    }
    if item["status"] == "ok":
        return response(200, body)
    return response(
        502,
        {
            **body,
            "message": error_message(provider, provider_status),
            "providerStatus": provider_status,
        },
    )


def api_url(event):
    """The URL of this API stage, for example https://abc123.execute-api.us-east-1.amazonaws.com/prod/"""
    request_context = event.get("requestContext") or {}
    domain = request_context.get("domainName")
    stage = request_context.get("stage")
    if not domain or not stage:
        return ""
    return f"https://{domain}/{stage}/"


def show_form(event, context):
    """GET / : return the upload page with its CSS, JS, API URL and model list written into it."""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    style = (STATIC_DIR / "css" / "style.css").read_text(encoding="utf-8")
    upload_js = (STATIC_DIR / "js" / "upload.js").read_text(encoding="utf-8")

    config = (
        "<script>\n"
        f"window.UPLOAD_API_URL = {json.dumps(api_url(event))};\n"
        f"window.MODELS = {json.dumps(MODELS)};\n"
        f"window.MAX_IMAGE_BYTES = {MAX_IMAGE_BYTES};\n"
        "</script>"
    )
    html = html.replace(STYLE_LINK_TAG, f"<style>\n{style}\n</style>")
    html = html.replace(CONFIG_SCRIPT_TAG, config)
    html = html.replace(UPLOAD_SCRIPT_TAG, f"<script>\n{upload_js}\n</script>")
    return response(200, html, content_type="text/html; charset=utf-8")
