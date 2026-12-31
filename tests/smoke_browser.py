"""Regression: sign in by submitting the actual form in a real browser."""
import os
import shutil

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait, Select
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.action_chains import ActionChains

base = os.getenv("MARS_SMOKE_URL", "http://127.0.0.1:8787")
frame_url = os.getenv("MARS_SMOKE_FRAME_URL")
options = Options()
options.add_argument("--headless=new")
options.add_argument("--no-sandbox")
options.add_argument("--disable-dev-shm-usage")
if frame_url:
    # Only the CI HTTPS proxy uses a temporary self-signed certificate.
    options.add_argument("--ignore-certificate-errors")
    options.add_argument("--window-size=1280,900")
binary = shutil.which("google-chrome") or shutil.which("chromium")
if binary:
    options.binary_location = binary
chromedriver = shutil.which("chromedriver")
service = Service(executable_path=chromedriver) if chromedriver else Service()
with webdriver.Chrome(service=service, options=options) as browser:
    browser.get(frame_url or base + "/")
    wait = WebDriverWait(browser, 15)
    if frame_url:
        wait.until(EC.frame_to_be_available_and_switch_to_it((By.ID, "mars-frame")))
    password = wait.until(EC.element_to_be_clickable((By.NAME, "password")))
    assert wait.until(lambda d: d.execute_script("return document.querySelector(\'.login-brand img\')?.naturalWidth === 192"))
    if frame_url:
        # Chrome can reject element.send_keys in a sandboxed iframe even when
        # the field is rendered; focus by clicking and use real keyboard input.
        password.click()
        ActionChains(browser).send_keys(os.environ["MARS_SMOKE_PASSWORD"]).perform()
        assert password.get_property("value") == os.environ["MARS_SMOKE_PASSWORD"], "Iframe password field did not receive keyboard input"
    else:
        password.send_keys(os.environ["MARS_SMOKE_PASSWORD"])
    browser.find_element(By.CSS_SELECTOR, "form button[type=submit]").click()
    wait.until(lambda d: d.execute_script(
        "return document.querySelector('meta[name=mars-runtime]')?.content === 'server'"))
    wait.until(lambda d: d.find_element(By.CSS_SELECTOR, ".topbar"))
    assert browser.execute_script("return window.location.href").rstrip("/") == base.rstrip("/")
    if frame_url:
        cookies = browser.execute_cdp_cmd("Network.getCookies", {"urls": [base + "/"]})["cookies"]
        cookie = next((c for c in cookies if c["name"] == "mars_ingress_session"), None)
        assert cookie and cookie["secure"] and cookie["httpOnly"]
        assert cookie["path"] == "/api/hassio_ingress/mars-ci-test-token/"
    assert wait.until(lambda d: d.execute_script("return document.querySelector(\'.mars-app-icon\')?.naturalWidth === 192"))
    result = browser.execute_async_script(
        "const done=arguments[0]; fetch(marsUrl('/api/v1/state')).then(r=>done(r.status)).catch(()=>done(0));")
    assert result == 200, f"Browser API returned {result}"

    def read_packet():
        return browser.execute_async_script(
            "const done=arguments[0]; fetch(marsUrl('/api/v1/state')).then(r=>r.json()).then(done).catch(()=>done(null));")

    def task_is(predicate):
        packet = read_packet()
        task = next((t for t in packet.get("state", {}).get("tasks", []) if t["id"] == 107), None)
        return task if task and predicate(task, packet) else False

    def saved():
        wait.until(lambda d: d.execute_script("return !!document.querySelector('#syncStatus.sync-ok')"))

    def choose(id, value):
        Select(wait.until(lambda d: d.find_element(By.ID, id))).select_by_value(value)

    def fill(name, value):
        element = wait.until(lambda d: d.find_element(By.NAME, name))
        element.clear()
        element.send_keys(str(value))

    def complete_dialog():
        return wait.until(lambda d: d.find_element(By.CSS_SELECTOR, ".modal form#modalForm"))

    # General facilities work must have only one building label.
    row = wait.until(lambda d: d.find_element(By.CSS_SELECTOR, 'tr[data-action="task:107"]'))
    assert row.find_elements(By.CSS_SELECTOR, "td.task-cell")[1].text == "Building 2"
    machine_row = browser.find_element(By.CSS_SELECTOR, 'tr[data-action="task:104"]')
    assert "Shop Crane 01" in machine_row.find_elements(By.CSS_SELECTOR, "td.task-cell")[1].text
    assert "Building 2" in machine_row.find_elements(By.CSS_SELECTOR, "td.task-cell")[1].text
    row.find_elements(By.CSS_SELECTOR, "td.task-cell")[0].click()
    choose("taskPriority", "7")
    saved()
    assert wait.until(lambda d: d.find_element(By.CSS_SELECTOR, 'td[data-task-due="107"]')).text == ""
    assert browser.find_elements(By.CSS_SELECTOR, ".drawer .held-date")
    assert task_is(lambda t,p: t["priority"] == 7 and t["due"] == p["today"])

    choose("taskPriority", "5")
    saved()
    assert task_is(lambda t,p: t["priority"] == 5 and t["due"] == p["today"])
    assert "Today" in browser.find_element(By.CSS_SELECTOR, 'td[data-task-due="107"]').text

    choose("taskStatus", "On hold")
    saved()
    assert browser.find_element(By.CSS_SELECTOR, 'td[data-task-due="107"]').text == ""
    choose("taskStatus", "In progress")
    saved()
    assert task_is(lambda t,p: t["status"] == "In progress" and t["due"] == p["today"])

    # Selecting Completed must open the dialog, not close the work order immediately.
    choose("taskStatus", "Completed")
    complete_dialog()
    assert task_is(lambda t,p: t["status"] == "In progress")
    browser.find_element(By.CSS_SELECTOR, '.modal [data-action="closeModal"]').click()
    assert task_is(lambda t,p: t["status"] == "In progress")

    # Explicit no-asset / zero labor is a valid acknowledgement.
    browser.find_element(By.CSS_SELECTOR, '.drawer [data-action="completeTask"]').click()
    complete_dialog()
    fill("laborMinutes", 0)
    choose("completionDowntime", "no")
    choose("completionAssetDecision", "none")
    fill("completionNotes", "Browser regression test only")
    browser.find_element(By.CSS_SELECTOR, ".modal button[type=submit]").click()
    saved()
    assert task_is(lambda t,p: t["status"] == "Completed" and t["completion"]["laborMinutes"] == 0
                   and t["completion"]["assetDecision"] == "none")
    assert "Completion record" in browser.find_element(By.CSS_SELECTOR, ".drawer").text

    # Reopen, then select an actual demo asset and track unplanned downtime.
    browser.find_element(By.CSS_SELECTOR, '.drawer [data-action="reopenTask"]').click()
    saved()
    assert task_is(lambda t,p: t["status"] == "Open" and len(t["completionHistory"]) == 1)
    browser.find_element(By.CSS_SELECTOR, '.drawer [data-action="completeTask"]').click()
    complete_dialog()
    fill("laborMinutes", 20)
    assert not browser.find_element(By.ID, "completionDowntimeDuration").is_displayed()
    choose("completionDowntime", "yes")
    assert browser.find_element(By.ID, "completionDowntimeDuration").is_displayed()
    assert browser.find_element(By.NAME, "downHours").get_property("required")
    assert browser.find_element(By.NAME, "downMinutes").get_property("required")
    fill("downMinutes", 10)
    browser.find_element(By.CSS_SELECTOR, ".modal .asset-picker-toggle").click()
    browser.find_element(By.CSS_SELECTOR, '.modal [data-action="assetPick:asset:204"]').click()
    browser.find_element(By.CSS_SELECTOR, ".modal button[type=submit]").click()
    saved()
    assert task_is(lambda t,p: t["status"] == "Completed" and t["assetId"] == 204
                   and t["completion"]["laborMinutes"] == 20 and t["completion"]["downtimeMinutes"] == 10)
    assert task_is(lambda t,p: t["completion"]["reportContext"]["loc"] == "Building 2")
    browser.find_element(By.CSS_SELECTOR, '.drawer [data-action="closeDrawer"]').click()
    if browser.execute_script("return window.matchMedia('(max-width:820px)').matches"):
        browser.find_element(By.CSS_SELECTOR, "button.menu-toggle").click()
    browser.find_element(By.CSS_SELECTOR, 'button[data-action="nav:reports"]').click()
    wait.until(lambda d: d.find_element(By.ID, "reportDays"))
    assert "Equipment reliability" in browser.find_element(By.CSS_SELECTOR, ".content").text
    report_row = wait.until(lambda d: d.find_element(By.CSS_SELECTOR, 'table.report-table button[data-action="related:asset:204"]'))
    assert "0.17 h" in report_row.find_element(By.XPATH, "./ancestor::tr").text
    choose("reportDays", "7")
    assert browser.find_element(By.CSS_SELECTOR, 'table.report-table button[data-action="related:asset:204"]')
    browser.find_element(By.CSS_SELECTOR, 'table.report-table button[data-action="related:asset:204"]').click()
    assert "Reliability" in browser.find_element(By.CSS_SELECTOR, ".drawer").text
    browser.find_element(By.CSS_SELECTOR, '.drawer [data-action="editAsset:204"]').click()
    wait.until(lambda d: d.find_element(By.CSS_SELECTOR, ".modal .report-settings summary")).click()
    fill("weeklyOperatingHours", 70)
    tracking = browser.find_element(By.CSS_SELECTOR, '.modal input[name="statsSince"]').find_element(By.XPATH, "./..").find_element(By.CSS_SELECTOR, '[data-date-text]')
    tracking.send_keys("12/01/2020")
    browser.find_element(By.NAME, "weeklyOperatingHours").click()
    browser.find_element(By.CSS_SELECTOR, ".modal button[type=submit]").click()
    saved()
    packet = read_packet()
    crane = next(a for a in packet["state"]["assets"] if a["id"] == 204)
    assert crane["weeklyOperatingHours"] == 70 and crane["statsSince"] == "2020-12-01"
    print("Real browser hold, release, completion, reopen, building label and reporting tests passed.")
    # Exercise actual account and file workflows on standalone Chrome in
    # addition to the existing host/Ingress work-order regression.
    if not frame_url:
        browser.execute_script("setPage('settings')")
        wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR,'[data-action="account:0"]'))).click()
        fill("username","qa-technician")
        fill("name","QA Technician")
        fill("password","qa-technician-example-password")
        browser.find_element(By.CSS_SELECTOR,".modal button[type=submit]").click()
        wait.until(lambda d:d.execute_script("return accounts.some(u=>u.username==='qa-technician')"))
        browser.execute_script("setPage('work');openDrawer('task',101)")
        file_input=wait.until(lambda d:d.find_element(By.CSS_SELECTOR,'input[data-record-file="tasks:101"]'))
        file_input.send_keys(os.path.abspath("mars/web/favicon.png"))
        wait.until(lambda d:d.execute_script("return attachments.some(a=>a.recordId===101&&a.name==='favicon.png')"))
        assert wait.until(lambda d:d.execute_script("return document.querySelector('.attachment-tile img')?.naturalWidth===32"))
        browser.execute_script("serverAction('syncLogout')")
        wait.until(lambda d:d.find_element(By.NAME,"username")).clear()
        fill("username","qa-technician")
        fill("password","qa-technician-example-password")
        browser.find_element(By.CSS_SELECTOR,"form button[type=submit]").click()
        wait.until(lambda d:d.execute_script("return !!document.querySelector('.topbar')"))
        assert "QA Technician" in browser.find_element(By.CSS_SELECTOR,".top-profile").text
        assert not browser.find_elements(By.CSS_SELECTOR,'[data-action="nav:settings"] + [data-action="nav:purchases"]')
        assert not browser.find_elements(By.CSS_SELECTOR,'[data-action="nav:purchases"]')
        assert read_packet()["user"]["role"]=="Technician"
        assert not read_packet()["state"]["prs"]
        assert browser.find_element(By.CSS_SELECTOR,'[data-action="task:101"]')
        print("Named account, scoped UI and real image upload passed.")
    if frame_url:
        # Run the actual UI logout action and verify the redirect stays within the iframe.
        browser.execute_script("serverAction('syncLogout')")
        wait.until(lambda d: d.find_element(By.NAME, "password"))
        assert browser.execute_script("return window.location.href") == base + "/login"
        print("HTTPS Ingress iframe: login, scoped secure cookie, work-order writes, reporting and logout passed.")
print("Real browser login and authenticated UI smoke test passed.")
