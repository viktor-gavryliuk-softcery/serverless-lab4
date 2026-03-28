"""
HTTP API для нотаток (варіант 2): POST/GET/DELETE + логування операцій у S3.
Подія — API Gateway HTTP API (v2) з Lambda proxy integration.
"""

import json
import os
import uuid
from datetime import datetime, timezone

import boto3

TABLE_NAME = os.environ["TABLE_NAME"]
LOG_BUCKET = os.environ["LOG_BUCKET"]

dynamodb = boto3.resource("dynamodb")
s3 = boto3.client("s3")
table = dynamodb.Table(TABLE_NAME)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def log_operation(operation: str, note_id: str | None, extra: dict | None = None) -> None:
    """Записує запис про операцію в S3 (об'єкт на кожну подію)."""
    key = f"logs/{datetime.now(timezone.utc).strftime('%Y/%m/%d')}/{uuid.uuid4()}.json"
    payload = {
        "operation": operation,
        "note_id": note_id,
        "timestamp": _utc_now_iso(),
        **(extra or {}),
    }
    s3.put_object(
        Bucket=LOG_BUCKET,
        Key=key,
        Body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        ContentType="application/json; charset=utf-8",
    )


def _response(status_code: int, body: dict | None = None, no_body: bool = False):
    out = {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
    }
    if no_body:
        out["body"] = ""
    else:
        out["body"] = json.dumps(body if body is not None else {})
    return out


def handler(event, context):
    try:
        http = event.get("requestContext", {}).get("http") or {}
        method = http.get("method", "")
        raw_path = event.get("rawPath") or ""
        path_params = event.get("pathParameters") or {}

        # POST /notes
        if method == "POST" and raw_path.rstrip("/") == "/notes":
            body_raw = event.get("body") or "{}"
            body = json.loads(body_raw) if isinstance(body_raw, str) else body_raw
            text = body.get("text", "")
            note_id = str(uuid.uuid4())
            created_at = _utc_now_iso()
            item = {"id": note_id, "text": text, "created_at": created_at}
            table.put_item(Item=item)
            log_operation("POST", note_id, {"created_at": created_at})
            return _response(201, {"id": note_id, "created_at": created_at})

        note_id = path_params.get("id")
        if not note_id and raw_path.startswith("/notes/"):
            note_id = raw_path.split("/notes/", 1)[-1].strip("/") or None

        # GET /notes/{id}
        if method == "GET" and note_id:
            resp = table.get_item(Key={"id": note_id})
            if "Item" not in resp:
                log_operation("GET", note_id, {"result": "not_found"})
                return _response(404, {"message": "Not found"})
            it = resp["Item"]
            log_operation("GET", note_id, {"result": "ok"})
            return _response(
                200,
                {
                    "id": it["id"],
                    "text": it.get("text", ""),
                    "created_at": it["created_at"],
                },
            )

        # DELETE /notes/{id}
        if method == "DELETE" and note_id:
            existing = table.get_item(Key={"id": note_id})
            if "Item" not in existing:
                log_operation("DELETE", note_id, {"result": "not_found"})
                return _response(404, {"message": "Not found"})
            table.delete_item(Key={"id": note_id})
            log_operation("DELETE", note_id, {"result": "deleted"})
            return {"statusCode": 204, "headers": {}, "body": ""}

        return _response(405, {"message": "Method Not Allowed"})
    except Exception as e:
        print(f"Error: {e!s}")
        return _response(500, {"message": "Internal Server Error"})
