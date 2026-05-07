import hashlib
import os
import time

import requests
from flask import Flask, jsonify, request

app = Flask(__name__)

VSPHONE_BASE = "https://api.vsphone.com/vsphone"
VMOS_BASE = "https://api.vmoscloud.com/vcpcloud"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS = {
    "Content-Type": "application/json",
    "Accept-Language": "en",
    "clientType": "web",
    "appVersion": "2.4.2300",
    "requestsource": "wechat-miniapp",
    "SupplierType": "0",
    "User-Agent": UA,
    "Origin": "https://cloud.vsphone.com",
    "Referer": "https://cloud.vsphone.com/",
}

VMOS_HEADERS = {
    "Content-Type": "application/json",
    "Accept-Language": "en",
    "clientType": "web",
    "appVersion": "3.4.2401",
    "requestsource": "wechat-miniapp",
    "SupplierType": "0",
    "User-Agent": UA,
    "Origin": "https://cloud.vmoscloud.com",
    "Referer": "https://cloud.vmoscloud.com/",
}


def md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _safe_json(r):
    try:
        return r.json()
    except Exception:
        return {"code": r.status_code, "msg": r.text}


def do_login(base, headers, email, password):
    payload = {
        "mobilePhone": email,
        "loginType": 1,
        "password": md5(password),
    }
    r = requests.post(f"{base}/api/user/login", headers=headers, json=payload, timeout=30)
    return _safe_json(r)


def with_token(base_headers, token, user_id):
    h = dict(base_headers)
    h["Token"] = token
    if user_id is not None:
        h["userId"] = str(user_id)
    return h


def get_gift_config(base, headers):
    r = requests.get(
        f"{base}/api/newUserGuide/getNewUserGuideConfig_V2", headers=headers, timeout=30
    )
    return _safe_json(r)


def vsphone_claim(headers, guide_id):
    r = requests.get(
        f"{VSPHONE_BASE}/api/newUserGuide/getNewUserReceiveEquipment",
        headers=headers,
        params={"guideId": guide_id},
        timeout=60,
    )
    return _safe_json(r)


def vmos_country_list(headers):
    r = requests.get(
        f"{VMOS_BASE}/api/newUserGuide/getCountryList", headers=headers, timeout=30
    )
    return _safe_json(r)


def vmos_claim(headers, guide_id, country_code, captcha=""):
    payload = {
        "guideId": guide_id,
        "countryCode": country_code,
        "captchaVerifyParam": captcha or "",
    }
    r = requests.post(
        f"{VMOS_BASE}/api/newUserGuide/getUserReceiveEquipment",
        headers=headers,
        json=payload,
        timeout=60,
    )
    return _safe_json(r)


def extract_guide_id(gift_resp):
    if not isinstance(gift_resp, dict):
        return None
    data = gift_resp.get("data")
    if isinstance(data, dict):
        return data.get("guideId") or data.get("id")
    if isinstance(data, list) and data:
        first = data[0] or {}
        return first.get("guideId") or first.get("id")
    return None


def pick_country_code(country_resp, preferred=None):
    if preferred:
        return preferred
    if not isinstance(country_resp, dict):
        return None
    data = country_resp.get("data") or []
    if isinstance(data, list) and data:
        first = data[0] or {}
        return (
            first.get("serverCode")
            or first.get("countryCode")
            or first.get("code")
        )
    return None


def read_credentials():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        email = data.get("email") or request.values.get("email", "")
        password = data.get("password") or request.values.get("password", "")
        country = data.get("countryCode") or request.values.get("countryCode", "")
        captcha = data.get("captchaVerifyParam") or request.values.get(
            "captchaVerifyParam", ""
        )
    else:
        email = request.args.get("email", "")
        password = request.args.get("password", "")
        country = request.args.get("countryCode", "")
        captcha = request.args.get("captchaVerifyParam", "")
    return (email or "").strip(), (password or "").strip(), (country or "").strip(), (
        captcha or ""
    ).strip()


def run_trial_flow(provider, email, password, country=None, captcha=""):
    if provider == "vsphone":
        base, headers_template = VSPHONE_BASE, DEFAULT_HEADERS
    elif provider == "vmos":
        base, headers_template = VMOS_BASE, VMOS_HEADERS
    else:
        return {"success": False, "message": "Unknown provider"}, 400

    started = time.time()
    result = {
        "success": False,
        "provider": provider,
        "email": email,
        "login": None,
        "gift": None,
        "claim": None,
        "elapsed_ms": 0,
    }

    login_resp = do_login(base, headers_template, email, password)
    result["login"] = login_resp

    if not isinstance(login_resp, dict) or login_resp.get("code") != 200:
        result["message"] = (login_resp or {}).get("msg", "Login failed")
        result["elapsed_ms"] = int((time.time() - started) * 1000)
        return result, 401

    data = login_resp.get("data") or {}
    token = data.get("token")
    user_id = data.get("userId") or (data.get("user") or {}).get("userId")

    if not token:
        result["message"] = "Login OK but token missing"
        result["elapsed_ms"] = int((time.time() - started) * 1000)
        return result, 502

    headers = with_token(headers_template, token, user_id)

    gift_resp = get_gift_config(base, headers)
    result["gift"] = gift_resp

    guide_id = extract_guide_id(gift_resp)
    if not guide_id:
        result["message"] = "No free trial gift available for this account"
        result["elapsed_ms"] = int((time.time() - started) * 1000)
        return result, 200

    result["guideId"] = guide_id

    if provider == "vsphone":
        claim_resp = vsphone_claim(headers, guide_id)
    else:
        country_resp = vmos_country_list(headers)
        result["countryList"] = country_resp
        country_code = pick_country_code(country_resp, country)
        result["countryCode"] = country_code
        if not country_code:
            result["message"] = "No country/server available for trial"
            result["elapsed_ms"] = int((time.time() - started) * 1000)
            return result, 200
        claim_resp = vmos_claim(headers, guide_id, country_code, captcha)

    result["claim"] = claim_resp

    if isinstance(claim_resp, dict) and claim_resp.get("code") == 200:
        result["success"] = True
        result["message"] = "Trial cloud claimed successfully"
    else:
        result["message"] = (claim_resp or {}).get("msg", "Claim failed")

    result["elapsed_ms"] = int((time.time() - started) * 1000)
    return result, 200


@app.route("/api/vsphone", methods=["GET", "POST"])
def api_vsphone():
    email, password, _country, _captcha = read_credentials()
    if not email or not password:
        return jsonify({
            "success": False,
            "step": "input",
            "message": "Missing email or password. Use /api/vsphone?email=&password=",
        }), 400
    body, status = run_trial_flow("vsphone", email, password)
    return jsonify(body), status


@app.route("/api/vmos", methods=["GET", "POST"])
def api_vmos():
    email, password, country, captcha = read_credentials()
    if not email or not password:
        return jsonify({
            "success": False,
            "step": "input",
            "message": "Missing email or password. Use /api/vmos?email=&password=",
        }), 400
    body, status = run_trial_flow("vmos", email, password, country, captcha)
    return jsonify(body), status


@app.route("/")
def index():
    return jsonify({
        "name": "cloud-trial-api",
        "endpoints": [
            "/api/vsphone?email=<email>&password=<password>",
            "/api/vmos?email=<email>&password=<password>"
            "&countryCode=<optional>&captchaVerifyParam=<optional>",
        ],
        "method": "GET or POST",
    })


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "30277"))
    app.run(host="0.0.0.0", port=port, debug=False)
