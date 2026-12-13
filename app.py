import json
import os
import sys
import time
import webbrowser
import requests
import streamlit as st
import streamlit.components.v1 as components
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service

TARGET_URL = (
    "https://www.district.in/sgw/events/buy-page/"
    "muthoot-fincorp-series-2nd-odi--india-vs-sri-lanka--bengaluru/"
    "shows/6b12e1c2c9fadb98eb53a606?open_queue=true"
)
# TARGET_URL ="https://www.district.in/sgw/events/buy-page/isl-2026-27--kerala-blasters-fc-vs-punjab-fc/shows/6b0d03494ce1fd3a8be6b85c/"

INTERVAL_SECONDS = 0.1
NOT_STARTED_MSG = "Ticket sales haven't started"

st.set_page_config(page_title="Ticket Booking", layout="centered")
st.title("Ticket Booking")

if "running" not in st.session_state:
    st.session_state.running = False
if "count" not in st.session_state:
    st.session_state.count = 0
if "stopped_reason" not in st.session_state:
    st.session_state.stopped_reason = None

st.caption(f"**Target URL:** {TARGET_URL}")
st.caption(f"**Interval:** {INTERVAL_SECONDS}s")

mode = st.radio(
    "Engine",
    ["selenium (Inspect Network Tab)", "requests (Direct Response)"],
)
api_url_filter = st.text_input(
    "Optional Network URL Filter (e.g., district.in or shows)",
    value="district.in",
    help="Only inspect JSON network responses whose URL contains this text.",
)
open_browser_every_hit = st.checkbox(
    "Also open URL in a new browser tab on every request",
    value=False,
)

col1, col2 = st.columns(2)
with col1:
    if st.button("Start", type="primary", use_container_width=True):
        st.session_state.running = True
        st.session_state.stopped_reason = None
with col2:
    if st.button("Stop", use_container_width=True):
        st.session_state.running = False


def open_in_new_browser_tab(url: str):
    """Automatically opens the URL in a new tab (browser JS + local OS fallback)."""
    # Local execution fallback (skipped on headless Linux servers like Streamlit Cloud)
    if os.name == "nt" or sys.platform == "darwin" or os.environ.get("DISPLAY"):
        try:
            webbrowser.open_new_tab(url)
        except Exception:
            pass

    # Browser-side auto-open with a unique nonce so Streamlit executes it every time
    nonce = time.time_ns()
    components.html(
        f"""
        <!-- open-{nonce} -->
        <script>
            (function() {{
                const target = {json.dumps(url)};
                const win = window.open(target, "_blank");
                if (!win) {{
                    const link = document.createElement("a");
                    link.href = target;
                    link.target = "_blank";
                    link.rel = "noopener noreferrer";
                    document.body.appendChild(link);
                    link.click();
                    link.remove();
                }}
            }})();
        </script>
        """,
        height=0,
        width=0,
    )


def get_selenium_driver():
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})

    if os.path.exists("/usr/bin/chromium") and os.path.exists("/usr/bin/chromedriver"):
        options.binary_location = "/usr/bin/chromium"
        service = Service("/usr/bin/chromedriver")
        driver = webdriver.Chrome(service=service, options=options)
    else:
        driver = webdriver.Chrome(options=options)

    driver.execute_cdp_cmd("Network.enable", {})
    return driver


def is_not_started_payload(body: str) -> bool:
    """Checks if a response body matches the 'Ticket sales haven't started' JSON."""
    if NOT_STARTED_MSG in body:
        return True
    try:
        parsed = json.loads(body)
        return (
            isinstance(parsed, dict)
            and parsed.get("result") == "error"
            and parsed.get("data") == []
            and parsed.get("message") == NOT_STARTED_MSG
        )
    except Exception:
        return False


def inspect_network_responses(driver, url_filter: str):
    """
    Reads Chrome DevTools Network logs and inspects JSON response bodies.
    Returns (sales_not_started_found, other_api_responses).
    """
    logs = driver.get_log("performance")
    not_started_found = False
    other_api_responses = []

    for entry in logs:
        try:
            msg = json.loads(entry["message"])["message"]
        except Exception:
            continue

        if msg.get("method") != "Network.responseReceived":
            continue

        params = msg.get("params", {})
        response = params.get("response", {})
        req_url = response.get("url", "")
        mime_type = response.get("mimeType", "").lower()

        if url_filter and url_filter not in req_url:
            continue
        if "json" not in mime_type:
            continue

        req_id = params.get("requestId")
        try:
            body = driver.execute_cdp_cmd(
                "Network.getResponseBody", {"requestId": req_id}
            ).get("body", "")
        except Exception:
            continue

        if not body:
            continue

        if is_not_started_payload(body):
            not_started_found = True
        else:
            try:
                parsed = json.loads(body)
                if isinstance(parsed, dict) and (
                    "result" in parsed or "message" in parsed or "data" in parsed
                ):
                    other_api_responses.append({"url": req_url, "body": body})
            except Exception:
                pass

    return not_started_found, other_api_responses


status_box = st.empty()
log_box = st.empty()

if st.session_state.running:
    driver = None
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        }
    )

    try:
        if mode.startswith("selenium"):
            status_box.info("Starting headless Chromium with Network Inspector...")
            driver = get_selenium_driver()

        status_box.info("Running and monitoring network responses...")
        while st.session_state.running:
            start_time = time.time()
            st.session_state.count += 1

            if open_browser_every_hit:
                open_in_new_browser_tab(TARGET_URL)

            try:
                if mode.startswith("selenium"):
                    old_handle = driver.current_window_handle
                    driver.switch_to.new_window("tab")
                    new_handle = driver.current_window_handle
                    driver.switch_to.window(old_handle)
                    driver.close()
                    driver.switch_to.window(new_handle)

                    driver.get_log("performance")
                    driver.get(TARGET_URL)
                    time.sleep(0.1)

                    not_started, other_responses = inspect_network_responses(
                        driver, api_url_filter.strip()
                    )

                    if not_started:
                        log_box.warning(
                            f"Attempt #{st.session_state.count} | "
                            f"Network says: \"{NOT_STARTED_MSG}\" — continuing..."
                        )
                    elif other_responses:
                        st.session_state.running = False
                        st.session_state.stopped_reason = other_responses[0]
                        open_in_new_browser_tab(TARGET_URL)
                        status_box.success(
                            "Change detected in Network response! Opened page in a new tab and stopped."
                        )
                        log_box.json(other_responses[0])
                        break
                    else:
                        log_box.info(
                            f"Attempt #{st.session_state.count} | "
                            "Page loaded; waiting for matching JSON network response..."
                        )
                else:
                    resp = session.get(TARGET_URL, timeout=5)
                    if is_not_started_payload(resp.text):
                        log_box.warning(
                            f"Request #{st.session_state.count} | "
                            f"Status: {resp.status_code} | \"{NOT_STARTED_MSG}\" — continuing..."
                        )
                    else:
                        st.session_state.running = False
                        st.session_state.stopped_reason = {
                            "status": resp.status_code,
                            "preview": resp.text[:500],
                        }
                        open_in_new_browser_tab(TARGET_URL)
                        status_box.success(
                            "Different response detected! Opened page in a new tab and stopped."
                        )
                        log_box.code(resp.text[:500])
                        break

            except Exception as e:
                log_box.error(f"Attempt #{st.session_state.count} failed: {e}")

            elapsed = time.time() - start_time
            time.sleep(max(0.0, INTERVAL_SECONDS - elapsed))

    finally:
        if driver is not None:
            driver.quit()
        session.close()
else:
    if st.session_state.stopped_reason:
        status_box.success("Stopped: Ticket status changed and page was opened.")
    else:
        status_box.info(f"Idle. Total opens so far: {st.session_state.count}")