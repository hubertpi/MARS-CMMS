"""Regression: sign in by submitting the actual form in a real browser."""
import os
import shutil

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

base = os.getenv("MARS_SMOKE_URL", "http://127.0.0.1:8787")
options = Options()
options.add_argument("--headless=new")
options.add_argument("--no-sandbox")
options.add_argument("--disable-dev-shm-usage")
binary = shutil.which("google-chrome") or shutil.which("chromium")
if binary:
    options.binary_location = binary
chromedriver = shutil.which("chromedriver")
service = Service(executable_path=chromedriver) if chromedriver else Service()
with webdriver.Chrome(service=service, options=options) as browser:
    browser.get(base + "/")
    wait = WebDriverWait(browser, 15)
    password = wait.until(lambda d: d.find_element(By.NAME, "password"))
    password.send_keys(os.environ["MARS_SMOKE_PASSWORD"])
    browser.find_element(By.CSS_SELECTOR, "form button[type=submit]").click()
    wait.until(lambda d: d.execute_script(
        "return document.querySelector('meta[name=mars-runtime]')?.content === 'server'"))
    wait.until(lambda d: d.find_element(By.CSS_SELECTOR, ".topbar"))
    assert browser.current_url.rstrip("/") == base.rstrip("/")
    result = browser.execute_async_script(
        "const done=arguments[0]; fetch('/api/v1/state').then(r=>done(r.status)).catch(()=>done(0));")
    assert result == 200, f"Browser API returned {result}"
print("Real browser login and authenticated UI smoke test passed.")
