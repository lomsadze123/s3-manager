"""Lecture 8: the Lambda functions of serverless/project_3_hf_upload (no AWS, no Hugging Face)."""

import base64
import importlib.util
import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import urllib3

from tests.conftest import make_client_error

PROJECT_DIR = Path(__file__).resolve().parents[1] / "serverless" / "project_3_hf_upload"
HANDLER_FILE = PROJECT_DIR / "handler.py"

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
GIF = b"GIF89a" + b"\x00" * 32
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 32

MODEL = "google/vit-base-patch16-224"
HF_ANSWER = [{"label": "tabby, tabby cat", "score": 0.93}, {"label": "tiger cat", "score": 0.05}]


@pytest.fixture
def handler(monkeypatch):
    """The Lambda module, loaded from its file, with fake S3, DynamoDB and HTTP clients."""
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("DYNAMO_DB_TABLE", "hfImageResults-prod")
    monkeypatch.setenv("UPLOAD_BUCKET", "hf-image-uploads-123-prod")
    monkeypatch.setenv("HF_API_TOKEN", "hf_test_token")
    monkeypatch.setenv("API_NINJAS_KEY", "ninjas_test_key")
    spec = importlib.util.spec_from_file_location("hf_upload_handler", HANDLER_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.s3 = MagicMock()
    module.dynamodb = MagicMock()
    module.http = MagicMock()
    hf_reply(module, 200, HF_ANSWER)
    return module


def hf_reply(module, status, body):
    """Make the fake Hugging Face answer with this status and JSON (or text) body."""
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    module.http.request.return_value = MagicMock(status=status, data=data)


def upload(image=PNG, model=MODEL, file_name="cat.png"):
    body = {
        "model": model,
        "fileName": file_name,
        "contentType": "image/png",
        "image": base64.b64encode(image).decode("ascii") if isinstance(image, bytes) else image,
    }
    return {"httpMethod": "POST", "body": json.dumps(body)}


def get_event(domain="abc123.execute-api.us-east-1.amazonaws.com", stage="prod"):
    return {"httpMethod": "GET", "body": None, "requestContext": {"domainName": domain, "stage": stage}}


def saved_item(handler):
    return handler.dynamodb.Table.return_value.put_item.call_args.kwargs["Item"]


def test_valid_upload_goes_to_s3_hugging_face_and_dynamodb(handler):
    response = handler.lambda_handler(upload(), None)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["model"] == MODEL
    assert body["result"] == HF_ANSWER
    assert body["imageKey"] == f"uploads/{body['id']}/cat.png"

    handler.s3.put_object.assert_called_once_with(
        Bucket="hf-image-uploads-123-prod", Key=body["imageKey"], Body=PNG, ContentType="image/png"
    )

    args, kwargs = handler.http.request.call_args
    assert args == ("POST", f"https://router.huggingface.co/hf-inference/models/{MODEL}")
    assert kwargs["body"] == PNG
    assert kwargs["headers"] == {"Authorization": "Bearer hf_test_token", "Content-Type": "image/png"}

    handler.dynamodb.Table.assert_called_with("hfImageResults-prod")
    item = saved_item(handler)
    assert item["id"] == body["id"]
    assert item["status"] == "ok"
    assert item["bucket"] == "hf-image-uploads-123-prod"
    assert item["imageKey"] == body["imageKey"]
    assert item["createdAt"] == item["updatedAt"]
    assert item["createdAt"].endswith("+00:00")


def test_scores_are_saved_as_decimal_because_dynamodb_rejects_float(handler):
    handler.lambda_handler(upload(), None)

    item = saved_item(handler)
    assert item["result"][0]["score"] == Decimal("0.93")
    assert isinstance(item["result"][0]["score"], Decimal)
    assert json.loads(item["resultRaw"]) == HF_ANSWER


@pytest.mark.parametrize(
    "image, mime_type",
    [(PNG, "image/png"), (JPEG, "image/jpeg"), (GIF, "image/gif"), (WEBP, "image/webp")],
)
def test_image_type_comes_from_the_file_bytes(handler, image, mime_type):
    handler.lambda_handler(upload(image=image), None)

    assert handler.s3.put_object.call_args.kwargs["ContentType"] == mime_type
    assert handler.http.request.call_args.kwargs["headers"]["Content-Type"] == mime_type


def test_data_url_prefix_is_accepted(handler):
    data_url = "data:image/png;base64," + base64.b64encode(PNG).decode("ascii")

    response = handler.lambda_handler(upload(image=data_url), None)

    assert response["statusCode"] == 200


@pytest.mark.parametrize(
    "event_kwargs, expected",
    [
        ({"model": "someone/unknown-model"}, "Unknown model"),
        ({"model": ["a", "list"]}, "Unknown model"),
        ({"image": "this is not base64!"}, "base64"),
        ({"image": ""}, "base64"),
        ({"image": b"%PDF-1.7 not an image"}, "not a JPEG, PNG, GIF or WEBP"),
    ],
)
def test_bad_uploads_are_rejected_before_anything_is_saved(handler, event_kwargs, expected):
    response = handler.lambda_handler(upload(**event_kwargs), None)

    assert response["statusCode"] == 400
    body = json.loads(response["body"])
    assert any(expected in error for error in body["errors"])
    handler.s3.put_object.assert_not_called()
    handler.http.request.assert_not_called()
    handler.dynamodb.Table.return_value.put_item.assert_not_called()


def test_too_big_image_is_rejected(handler):
    big = PNG + b"\x00" * handler.MAX_IMAGE_BYTES

    response = handler.lambda_handler(upload(image=big), None)

    assert response["statusCode"] == 400
    assert "larger than 4 MB" in " ".join(json.loads(response["body"])["errors"])


@pytest.mark.parametrize("body", ["not json", "[1, 2]", "", None])
def test_body_that_is_not_a_json_object_is_rejected(handler, body):
    response = handler.lambda_handler({"body": body}, None)

    assert response["statusCode"] == 400
    handler.s3.put_object.assert_not_called()


def test_base64_encoded_body_is_decoded(handler):
    event = upload()
    event["body"] = base64.b64encode(event["body"].encode("utf-8")).decode("ascii")
    event["isBase64Encoded"] = True

    assert handler.lambda_handler(event, None)["statusCode"] == 200


@pytest.mark.parametrize(
    "name, expected",
    [("../../etc/passwd", "passwd"), ("my cat (1).png", "my_cat_1_.png"), ("", "image"), (None, "image")],
)
def test_file_name_is_made_safe_for_the_s3_key(handler, name, expected):
    assert handler.safe_file_name(name) == expected


def test_hugging_face_error_is_saved_and_returns_502(handler):
    hf_reply(handler, 503, {"error": "Model is currently loading", "estimated_time": 20.0})

    response = handler.lambda_handler(upload(), None)

    assert response["statusCode"] == 502
    body = json.loads(response["body"])
    assert body["providerStatus"] == 503
    assert body["result"]["error"] == "Model is currently loading"
    item = saved_item(handler)
    assert item["status"] == "error"
    assert item["id"] == body["id"]
    handler.s3.put_object.assert_called_once()


def test_hugging_face_text_answer_is_kept_as_text(handler):
    hf_reply(handler, 500, b"Internal Server Error")

    response = handler.lambda_handler(upload(), None)

    assert json.loads(response["body"])["result"] == "Internal Server Error"
    assert saved_item(handler)["result"] == "Internal Server Error"


def test_hugging_face_timeout_is_saved_as_error(handler):
    handler.http.request.side_effect = urllib3.exceptions.ReadTimeoutError(None, None, "timed out")

    response = handler.lambda_handler(upload(), None)

    assert response["statusCode"] == 502
    assert json.loads(response["body"])["providerStatus"] == 504
    assert saved_item(handler)["status"] == "error"


def test_hugging_face_out_of_credits_points_to_api_ninjas(handler):
    hf_reply(handler, 402, {"error": "Purchase pre-paid credits to continue using Inference Providers."})

    response = handler.lambda_handler(upload(), None)

    assert response["statusCode"] == 502
    body = json.loads(response["body"])
    assert "credits are used up" in body["message"]
    assert "API Ninjas" in body["message"]
    item = saved_item(handler)
    assert item["status"] == "error"
    assert item["providerStatus"] == 402
    assert item["provider"] == "Hugging Face"


def test_api_ninjas_model_is_sent_to_api_ninjas(handler):
    answer = [{"label": "cat", "confidence": "0.97", "bounding_box": {"x1": "1", "y1": "2", "x2": "3", "y2": "4"}}]
    hf_reply(handler, 200, answer)

    response = handler.lambda_handler(upload(image=JPEG, model=handler.API_NINJAS_MODEL), None)

    assert response["statusCode"] == 200
    body = json.loads(response["body"])
    assert body["provider"] == "API Ninjas"
    assert body["result"] == answer

    args, kwargs = handler.http.request.call_args
    assert args == ("POST", "https://api.api-ninjas.com/v1/objectdetection")
    assert kwargs["headers"] == {"X-Api-Key": "ninjas_test_key"}
    assert kwargs["fields"] == {"image": ("image.jpeg", JPEG, "image/jpeg")}
    assert "Authorization" not in kwargs["headers"]  # the Hugging Face token never goes to API Ninjas

    item = saved_item(handler)
    assert item["provider"] == "API Ninjas"
    assert item["model"] == "api-ninjas/objectdetection"
    assert item["status"] == "ok"
    assert item["providerStatus"] == 200


def test_api_ninjas_works_without_a_hugging_face_token(handler):
    handler.HF_API_TOKEN = ""

    response = handler.lambda_handler(upload(model=handler.API_NINJAS_MODEL), None)

    assert response["statusCode"] == 200


def test_missing_api_ninjas_key_returns_500_without_calling_anything(handler):
    handler.API_NINJAS_KEY = ""

    response = handler.lambda_handler(upload(model=handler.API_NINJAS_MODEL), None)

    assert response["statusCode"] == 500
    assert "API_NINJAS_KEY" in json.loads(response["body"])["message"]
    handler.s3.put_object.assert_not_called()
    handler.http.request.assert_not_called()


def test_api_ninjas_error_names_the_provider(handler):
    hf_reply(handler, 400, {"error": "Invalid API Key."})

    response = handler.lambda_handler(upload(model=handler.API_NINJAS_MODEL), None)

    assert response["statusCode"] == 502
    assert json.loads(response["body"])["message"] == "API Ninjas returned an error (400)"


def test_dropdown_offers_every_hugging_face_model_and_api_ninjas(handler):
    assert set(handler.HF_MODELS) < set(handler.MODELS)
    assert handler.API_NINJAS_MODEL in handler.MODELS


def test_missing_token_returns_500_without_calling_anything(handler):
    handler.HF_API_TOKEN = ""

    response = handler.lambda_handler(upload(), None)

    assert response["statusCode"] == 500
    handler.s3.put_object.assert_not_called()
    handler.http.request.assert_not_called()


def test_s3_error_returns_500(handler):
    handler.s3.put_object.side_effect = make_client_error("NoSuchBucket")

    response = handler.lambda_handler(upload(), None)

    assert response["statusCode"] == 500
    assert json.loads(response["body"]) == {"message": "Could not save the image"}
    handler.http.request.assert_not_called()


def test_dynamodb_error_returns_500(handler):
    handler.dynamodb.Table.return_value.put_item.side_effect = make_client_error(
        "ResourceNotFoundException"
    )

    response = handler.lambda_handler(upload(), None)

    assert response["statusCode"] == 500
    assert json.loads(response["body"])["message"] == "Could not save the result"


def test_every_response_allows_any_origin(handler):
    ok = handler.lambda_handler(upload(), None)
    bad = handler.lambda_handler({"body": "nope"}, None)

    for response in (ok, bad):
        assert response["headers"]["Access-Control-Allow-Origin"] == "*"


def test_show_form_writes_css_js_api_url_and_models_into_the_page(handler):
    response = handler.show_form(get_event(), None)

    assert response["statusCode"] == 200
    assert response["headers"]["Content-Type"] == "text/html; charset=utf-8"
    html = response["body"]
    assert 'window.UPLOAD_API_URL = "https://abc123.execute-api.us-east-1.amazonaws.com/prod/";' in html
    assert f"window.MODELS = {json.dumps(handler.MODELS)};" in html
    assert "<script src=" not in html
    assert 'href="css/style.css"' not in html
    static = PROJECT_DIR / "static-web"
    assert (static / "js" / "upload.js").read_text(encoding="utf-8") in html
    assert (static / "css" / "style.css").read_text(encoding="utf-8") in html
    assert 'id="uploadForm"' in html


def test_page_has_the_tags_show_form_replaces(handler):
    html = (PROJECT_DIR / "static-web" / "index.html").read_text(encoding="utf-8")

    assert handler.STYLE_LINK_TAG in html
    assert handler.CONFIG_SCRIPT_TAG in html
    assert handler.UPLOAD_SCRIPT_TAG in html
    for element_id in ("image", "model", "submitButton", "preview", "result"):
        assert f'id="{element_id}"' in html


def test_api_url_is_empty_without_request_context(handler):
    assert handler.api_url({}) == ""
