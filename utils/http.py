import json
import os

import httpx
from typing import Optional, Dict, Any
from config.config import BASE_URL, API_BASE_PATH, DEFAULT_TENANT
from utils.errors import api_error


def _with_request_context(result: Dict[str, Any], method: str, endpoint: str) -> Dict[str, Any]:
    # Query strings and fragments can contain credentials or other user input.
    path = endpoint.split("?", 1)[0].split("#", 1)[0]
    return {**result, "method": method.upper(), "endpoint": path}


def _response_error(response: httpx.Response, method: str, endpoint: str) -> Dict[str, Any]:
    text = response.text
    try:
        body = json.loads(text)
    except ValueError:
        body = None

    if isinstance(body, dict):
        # Fineract validation errors are a list; a malformed value must not mask the HTTP status.
        if "errors" in body and not isinstance(body["errors"], list):
            body.pop("errors")
        # OAuth uses different names for its user-facing message and error code.
        if isinstance(body.get("error"), str) and isinstance(body.get("error_description"), str):
            message = body.get("defaultUserMessage")
            if not isinstance(message, str) or not message.strip():
                body["defaultUserMessage"] = body["error_description"]
            code = body.get("userMessageGlobalisationCode")
            if not isinstance(code, str) or not code.strip():
                body["userMessageGlobalisationCode"] = body["error"]
        text = json.dumps(body)

    return _with_request_context(api_error(response.status_code, text), method, endpoint)


async def make_request(
    method: str,
    endpoint: str,
    auth: Optional[str] = None,
    data: Optional[Dict] = None,
    tenant: str = DEFAULT_TENANT,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Make HTTP request to the API. `headers` are extra request headers (e.g. a step-up token)."""
    url = f"{BASE_URL}{API_BASE_PATH}{endpoint}"
    safe_url = url.split("?", 1)[0].split("#", 1)[0]
    request_headers = {
        "Fineract-Platform-TenantId": tenant,
        "Content-Type": "application/json",
    }
    if headers:
        request_headers.update(headers)

    if auth:
        request_headers["Authorization"] = auth

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.request(method=method, url=url, headers=request_headers, json=data)

            if response.status_code >= 400:
                return _response_error(response, method, endpoint)

            try:
                return response.json()
            except ValueError:
                return {"message": "Success", "status_code": response.status_code}

    except httpx.TimeoutException:
        return _with_request_context(
            {"error": True, "status_code": 408, "message": f"Request timed out for {method} {safe_url}"},
            method,
            endpoint,
        )
    except httpx.ConnectError:
        return _with_request_context(
            {"error": True, "status_code": 503, "message": f"Cannot connect to server: {safe_url}"}, method, endpoint
        )
    except Exception as e:
        return _with_request_context({"error": True, "status_code": 500, "message": str(e)}, method, endpoint)


async def make_upload_request(
    method: str,
    endpoint: str,
    auth: Optional[str] = None,
    form: Optional[Dict[str, str]] = None,
    file_path: str = "",
    tenant: str = DEFAULT_TENANT,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Make a multipart HTTP request (file upload, e.g. client documents).

    ``form`` carries the string fields Fineract expects alongside the file
    (name/description); the file goes out under the part name ``file``,
    which is what Fineract's document upload endpoints read.

    The Content-Type header is deliberately left out: the multipart
    boundary only exists once httpx encodes the body. Error shapes mirror
    ``make_request`` so callers learn one convention.
    """
    url = f"{BASE_URL}{API_BASE_PATH}{endpoint}"
    safe_url = url.split("?", 1)[0].split("#", 1)[0]
    request_headers = {"Fineract-Platform-TenantId": tenant}
    if headers:
        request_headers.update(headers)
    if auth:
        request_headers["Authorization"] = auth
    if not file_path:
        return _with_request_context(api_error(400, "no file provided to upload"), method, endpoint)
    if not os.path.isfile(file_path):
        return _with_request_context(api_error(404, f"file not found: {file_path}"), method, endpoint)

    try:
        with open(file_path, "rb") as fh:
            content = fh.read()
        if not content:
            return _with_request_context(api_error(400, f"{file_path} is empty"), method, endpoint)
        if len(content) > 40 * 1024 * 1024:
            return _with_request_context(
                api_error(400, f"{file_path} is over 40 MB — compress or retake the capture"), method, endpoint
            )

        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.request(
                method=method,
                url=url,
                headers=request_headers,
                data=form or {},
                files={"file": (os.path.basename(file_path), content)},
            )

            if response.status_code >= 400:
                return _response_error(response, method, endpoint)
            try:
                return response.json()
            except ValueError:
                return {"message": "Success", "status_code": response.status_code}

    except httpx.TimeoutException:
        return _with_request_context(
            {"error": True, "status_code": 408, "message": f"Request timed out for {method} {safe_url}"},
            method,
            endpoint,
        )
    except httpx.ConnectError:
        return _with_request_context(
            {"error": True, "status_code": 503, "message": f"Cannot connect to server: {safe_url}"}, method, endpoint
        )
    except OSError as e:
        return _with_request_context(api_error(400, f"cannot read {file_path}: {str(e)}"), method, endpoint)
    except Exception as e:
        return _with_request_context({"error": True, "status_code": 500, "message": str(e)}, method, endpoint)
