#!/usr/bin/env node
// Playwright verification for the real Home Assistant Supervisor
// integration test (.github/workflows/ha-integration.yaml). By the time
// this runs, scripts/ci/ha_integration_setup.sh has already made
// Supervisor discover, build, install, and start this add-on for real -
// this script's job is to prove a real user could actually reach and use
// it: log in to Home Assistant, open the add-on's sidebar panel, and
// confirm the resulting iframe is genuinely proxied through HA's ingress
// (not a same-origin coincidence) with real app content inside it.
//
// Unlike e2e/smoke.mjs (which loads the add-on directly on its bare port,
// with no HA in front of it at all), the ingress assertion here is the
// entire point - see assertRealIngress() below. Direct-port access is used
// only as an earlier, secondary readiness probe elsewhere in this job
// (ha_integration_setup.sh's cmd_start), never here as proof ingress
// itself works.
//
// Further checks exist specifically because nothing else in this repo's CI
// can exercise them - neither e2e/smoke.mjs (bare docker run, no Supervisor
// at all) nor frontend/e2e/'s standalone-server suite (no real HA Core to
// talk to) can reach any of these code paths:
//   1. checkHaNotification() - clicks the Automations tab's real "Send
//      test HA notification" button and confirms Home Assistant's own
//      API actually accepted it. This is the add-on's homeassistant_api
//      integration (config.yaml's `homeassistant_api: true`, backed by a
//      real Supervisor-issued token) genuinely round-tripping through
//      Supervisor to Core, not a mock.
//   2. checkAddonSupervisorTabs() - navigates to Home Assistant's OWN
//      Settings > Apps > <this add-on> page (not the app's ingress UI at
//      all) and checks its Info, Configuration, and Log tabs. Proves
//      Supervisor's own per-app UI - the surface a real user actually
//      installs/configures/troubleshoots this add-on through - genuinely
//      reflects this add-on's real state: a real "Running" status plus
//      working Open Web UI/Stop controls (Info), config.yaml's real
//      options schema rendering as a real form (Configuration, added
//      2026-09-09 - previously only the Log tab was checked here), and
//      real captured container log output (Log).
// Both selectors/URLs below were confirmed by hand against a real running
// instance, not guessed from documentation - see CLAUDE.md's note on this
// workflow for why that matters here specifically (HA's frontend is
// heavily shadow-DOM based, and has silently renamed UI sections between
// versions - "Add-ons" is labelled "Apps" as of the version this job
// currently pins).
//
// Usage: node ha_integration_smoke.mjs <ha-base-url> <addon-slug> <panel-title> <addon-name>
//   e.g. node ha_integration_smoke.mjs http://127.0.0.1:8123 \
//          local_blink_clip_downloader "Blink Clips" "Blink Clip Downloader"

import { chromium } from "playwright";
import { completeOnboarding } from "./lib/ha_onboarding.mjs";
import { openSidebarItemByLabel, openSidebarPanel } from "./lib/ha_sidebar.mjs";
import { TAB_CHECKS } from "./smoke.mjs";

const [baseUrl, addonSlug, panelTitle, addonName] = process.argv.slice(2);
if (!baseUrl || !addonSlug || !panelTitle || !addonName) {
  console.error(
    'Usage: node ha_integration_smoke.mjs <ha-base-url> <addon-slug> "<panel-title>" "<addon-name>"',
  );
  process.exit(1);
}

// The full TAB_CHECKS set, not just a representative subset - this used to
// be four tabs on the theory that smoke.mjs's own bare-docker-run check
// already proves each tab's content is correct, so re-asserting that here
// too would just be redundant. That reasoning covers *content* correctness,
// but not this job's own actual purpose: proving every tab still renders
// real content specifically *through Supervisor's real ingress proxy*
// (iframe + auth + path rewriting), which is a materially different code
// path smoke.mjs's bare-port access never touches at all. "automations"
// must stay last - checkHaNotification() below assumes it's already the
// active tab.
const TABS_TO_VERIFY = Object.keys(TAB_CHECKS).filter((tab) => tab !== "automations").concat("automations");

/** One thing the Automations tab can create in Home Assistant, and where to
 * go looking for it afterwards.
 *
 * Deliberately one of each kind Core's config API supports, because each
 * takes a different path through ha_config.py's normalize_config(): an
 * automation passes straight through, a script has to be unwrapped from
 * the id it nests its body under, and a scene from a one-item list whose
 * `id` Core injects itself. A mistake in any one of those three would show
 * up only here.
 *
 * `createdName` is both what the tab reports on success and what Home
 * Assistant lists the object under — the same string, which is the point
 * of ha_config.created_name returning a name rather than an entity id.
 */
const CREATABLE = [
  {
    builderTab: "Automations",
    recipe: "Daily summary",
    createdName: "Blink – daily summary",
    haPath: "/config/automation/dashboard",
    haWhere: "Settings > Automations & scenes > Automations",
  },
  {
    builderTab: "Scripts & Helpers",
    recipe: "Send a snapshot of every camera",
    createdName: "Blink – send every camera snapshot",
    haPath: "/config/script/dashboard",
    haWhere: "Settings > Automations & scenes > Scripts",
  },
  {
    builderTab: "Scripts & Helpers",
    recipe: "Security alert lighting scene",
    createdName: "Blink security alert",
    haPath: "/config/scene/dashboard",
    haWhere: "Settings > Automations & scenes > Scenes",
  },
];

const OWNER = {
  name: "CI Integration Test",
  username: "ci-integration-test",
  password: "ci-integration-test-password-1",
};

/**
 * The marker this job restarts the add-on around: written through the real
 * ingress-proxied UI during the run below, then read back by
 * ha_integration_setup.sh's `assert-persisted` once Supervisor has
 * recreated the container. Together they prove the add-on's /data volume —
 * which holds the bundled PostgreSQL cluster as well as this settings file
 * — genuinely survives the container being replaced, the exact transition
 * an *upgrade* puts an existing install through.
 *
 * Declared up here, not beside writePersistenceMarker() at the bottom of
 * the file: everything below the top-level `try` is still in the temporal
 * dead zone while that block runs, so a `const` there is unreadable from
 * inside it even though the hoisted function that reads it is callable.
 *
 * Kept in step with the literal in ha-integration.yaml's "Verify settings
 * written before the restart survived it" step — if the two ever drift,
 * that step fails loudly rather than passing vacuously.
 */
export const PERSISTENCE_MARKER =
  "ha-integration-marker.apps.googleusercontent.com";

const issues = [];

console.log(`Completing onboarding at ${baseUrl} ...`);
await completeOnboarding(baseUrl, OWNER);
console.log("Onboarding complete.");

const browser = await chromium.launch();
const page = await browser.newPage();

page.on("console", (msg) => {
  if (msg.type() === "error") issues.push(`console error: ${msg.text()}`);
});
page.on("pageerror", (err) => issues.push(`page error: ${err.message}`));

// Every request the app makes goes back through ingress's rewritten path,
// and a page whose assets or API calls are 404ing through that proxy still
// renders its empty states perfectly. Console errors alone don't catch it:
// a failed fetch() that the app handles gracefully logs nothing. Scoped to
// ingress URLs so Home Assistant's own frontend traffic (which legitimately
// probes some endpoints expecting 404s) can't fail this job.
//
// Recorded rather than asserted inline: the requests fire continuously as
// tabs mount, so they are reported once at the end alongside every other
// issue instead of racing whichever check happens to be running.
const badResponses = [];
page.on("response", (res) => {
  const url = res.url();
  if (!url.includes("hassio_ingress")) return;
  if (res.status() >= 400) badResponses.push(`${res.status()} ${url}`);
});
page.on("requestfailed", (req) => {
  const url = req.url();
  if (!url.includes("hassio_ingress")) return;
  // Navigations away and the deliberate teardown at the end abort in-flight
  // requests; those are noise, not breakage.
  const failure = req.failure()?.errorText ?? "";
  if (failure.includes("ERR_ABORTED")) return;
  badResponses.push(`${failure} ${url}`);
});

async function saveFailureArtifacts(label) {
  try {
    await page.screenshot({
      path: `ha-integration-failure-${label}.png`,
      fullPage: true,
    });
    console.error(`Saved failure screenshot: ha-integration-failure-${label}.png`);
  } catch (err) {
    console.error(`Could not capture failure screenshot: ${err.message}`);
  }
}

try {
  console.log(`Logging in at ${baseUrl} ...`);
  await page.goto(baseUrl, { waitUntil: "load", timeout: 20000 });
  await page.locator('input[name="username"]').fill(OWNER.username);
  await page.locator('input[name="password"]').fill(OWNER.password);
  await page.getByRole("button", { name: /log in/i }).click();
  await page.waitForURL(/\/home\//, { timeout: 20000 });
  console.log("Logged in, landed on the real HA dashboard.");

  // Which element to click, and how, lives in lib/ha_sidebar.mjs (Home Assistant's
  // sidebar markup has changed under this job before). Here, first verify via
  // the href that a real sidebar link exists at all, for a clear failure
  // message if the ingress panel was never added.
  const panelLinkExists = await page
    .locator(`a[href="/${addonSlug}"]`)
    .count();
  if (panelLinkExists === 0) {
    throw new Error(
      `No sidebar link to /${addonSlug} found - the add-on's ingress panel isn't in the HA sidebar ` +
        `(check that ha_integration_setup.sh's enable-ingress-panel step actually ran and succeeded)`,
    );
  }
  console.log(`Clicking the "${panelTitle}" sidebar panel...`);
  await openSidebarPanel(page, addonSlug, panelTitle);

  await assertRealIngress(page, issues);

  const frame = page.frameLocator("iframe").first();
  await frame
    .locator('.app-nav-tab[data-tab="library"]')
    .waitFor({ state: "visible", timeout: 20000 });
  console.log("Real app content rendered inside the ingress iframe.");
  await checkThemeFollowsHa(page, frame, issues);

  for (const tab of TABS_TO_VERIFY) {
    const check = TAB_CHECKS[tab];
    const navBtn = frame.locator(`.app-nav-tab[data-tab="${tab}"]`);
    if ((await navBtn.count()) === 0) {
      if (check.optional) {
        console.log(`Tab "${tab}" not present (optional) - skipping`);
        continue;
      }
      issues.push(`[${tab}] nav tab missing from the sidebar inside ingress`);
      continue;
    }
    console.log(`Clicking tab through ingress: ${tab}`);
    await navBtn.click();
    await frame
      .locator(`.app-nav-tab.active[data-tab="${tab}"]`)
      .waitFor({ state: "visible", timeout: 5000 });
    try {
      await frame
        .locator(`#page-${tab}`)
        .getByText(check.loadedText, { exact: false })
        .first()
        .waitFor({ state: "visible", timeout: 12000 });
      console.log(`  content rendered: "${check.loadedText}"`);
    } catch {
      issues.push(
        `[${tab}] expected to see "${check.loadedText}" render through ingress, but it never appeared`,
      );
    }
  }

  await checkIngressApi(page, issues);
  await checkAppHeadersThroughIngress(page, issues);
  await writePersistenceMarker(frame, issues);

  // TABS_TO_VERIFY ends with "automations", so that tab is already active.
  await frame.locator('.app-nav-tab[data-tab="automations"]').click();
  await frame
    .locator('.app-nav-tab.active[data-tab="automations"]')
    .waitFor({ state: "visible", timeout: 5000 });
  await checkHaNotification(frame, issues);
  const createdInHa = await checkHaConfigCreate(frame, issues);

  await checkIngressSurvivesReload(page, addonSlug, issues);

  // Leaves the iframe for good - everything below is Home Assistant's own
  // top-level UI, so this has to come after the ingress checks.
  await checkCreatedObjectsAppearInHomeAssistant(page, baseUrl, createdInHa, issues);

  // Escapes the ingress iframe entirely - everything from here on is
  // Home Assistant's own top-level UI, not the app's.
  await checkAddonEntities(page, issues);
  await checkAddonSupervisorTabs(page, baseUrl, addonSlug, addonName, issues);

  if (badResponses.length > 0) {
    // De-duplicated: one broken asset referenced by every tab would
    // otherwise bury the rest of the report under near-identical lines.
    for (const line of [...new Set(badResponses)]) {
      issues.push(`failed request through ingress: ${line}`);
    }
  }

  if (issues.length > 0) {
    await saveFailureArtifacts("issues");
    console.error(`Found ${issues.length} issue(s):`);
    for (const issue of issues) console.error(` - ${issue}`);
    process.exit(1);
  }

  console.log(
    "Home Assistant integration check passed: onboarded, logged in, opened the real ingress panel, " +
      "confirmed real app content through it for every tab, verified a real round trip through Home " +
      "Assistant's own API, and confirmed Supervisor's own Info/Configuration/Log pages for this add-on " +
      "all render real content.",
  );
} catch (err) {
  console.error(`Integration check failed: ${err.message}`);
  await saveFailureArtifacts("error");
  process.exitCode = 1;
} finally {
  await browser.close();
}

/**
 * The app takes Home Assistant's light or dark look, which it can only read
 * from the page around its frame. The browser stays on light throughout, so
 * a dark app can only have come from Home Assistant's own setting.
 */
async function checkThemeFollowsHa(page, frame, issuesList) {
  // The same event Home Assistant's profile page sends; null is "auto".
  const setHaTheme = (dark) =>
    page.evaluate((value) => {
      document.querySelector("home-assistant").dispatchEvent(
        new CustomEvent("settheme", {
          detail: { dark: value === null ? undefined : value },
          bubbles: true,
          composed: true,
        }),
      );
    }, dark);
  try {
    for (const [dark, expected] of [
      [true, "dark"],
      [false, "light"],
    ]) {
      await setHaTheme(dark);
      await frame
        .locator(`body.${expected}`)
        .waitFor({ state: "attached", timeout: 10000 });
    }
    console.log("The app follows Home Assistant's light and dark setting.");
  } catch (err) {
    issuesList.push(
      `the app did not follow Home Assistant's theme: ${err.message}`,
    );
  } finally {
    await setHaTheme(null).catch(() => {});
  }
}

/**
 * The whole point of this script over e2e/smoke.mjs: prove the app is
 * reached through HA's real ingress proxy, not merely that *some* iframe
 * happens to show up. Home Assistant's ingress URLs are always
 * /api/hassio_ingress/<token>/ (confirmed empirically against a real
 * Supervisor instance) - anything else means the sidebar panel silently
 * fell back to something other than a genuine ingress-proxied route, which
 * would be a real bug worth failing loudly on rather than treating as
 * close enough.
 */
async function assertRealIngress(page, issuesList) {
  const iframe = page.locator("iframe").first();
  const src = await iframe.getAttribute("src").catch(() => null);
  if (!src || !/^\/api\/hassio_ingress\//.test(src)) {
    issuesList.push(
      `Panel iframe src was "${src}" - expected a real /api/hassio_ingress/<token>/ ingress URL. ` +
        `This must never be the add-on's direct port/origin.`,
    );
  } else {
    console.log(`Confirmed genuine ingress iframe: ${src}`);
  }
}

/**
 * The add-on creating real configuration in real Home Assistant.
 *
 * Nothing else in CI can prove this: it needs Supervisor to validate the
 * add-on's token, re-issue the call to Core as the Supervisor user (which
 * Core creates in the admin group), and Core's own config API — which is
 * @require_admin — to accept it. A mocked response proves none of that.
 */
async function checkHaConfigCreate(frame, issuesList) {
  const created = [];
  for (const item of CREATABLE) {
    console.log(`Creating "${item.createdName}" from the Automations tab...`);
    try {
      // The builders live in a lazy PrimeVue Tabs, so only the open panel
      // exists in the DOM - the listbox locator below can never collide
      // with a hidden one.
      await frame.getByRole("tab", { name: item.builderTab }).click();
      const picker = frame.locator(".recipe-listbox");
      await picker.waitFor({ state: "visible", timeout: 10000 });
      // Filter rather than scroll: the automations catalogue is long
      // enough that the wanted row starts out below the fold.
      await picker.getByPlaceholder("Search").fill(item.recipe);
      await picker.getByText(item.recipe, { exact: true }).click();

      await frame
        .getByRole("button", { name: "Create in Home Assistant" })
        .click();
      // Scoped to the success banner's own <strong>, not the whole frame:
      // the generated YAML shows the same alias on its own `alias:` line,
      // so an unscoped match finds two elements and Playwright's strict
      // mode throws.
      await frame
        .locator(".recipe-note strong")
        .filter({ hasText: item.createdName })
        .waitFor({ state: "visible", timeout: 20000 });
      console.log(`  created "${item.createdName}".`);
      created.push(item);
    } catch (err) {
      issuesList.push(
        `"Create in Home Assistant" never reported "${item.createdName}" (${err.message}) - ` +
          `the add-on's write to Home Assistant's config API failed. If the message mentions an ` +
          `administrator, Supervisor's proxy is no longer reaching Core as an admin user.`,
      );
    }
  }
  if (created.length) {
    console.log(
      "  confirmed: Home Assistant's config API accepted the add-on's writes (admin scope through the Supervisor proxy).",
    );
  }
  return created;
}

/**
 * The other half of the create: that the objects really exist in Home
 * Assistant, seen from Home Assistant's own UI rather than from the
 * add-on's report of its own success.
 *
 * This leaves the ingress iframe behind entirely. A write that Core's
 * config API accepted but that never reached automations.yaml/scripts.yaml/
 * scenes.yaml, or that landed there in a shape Core then refused to load,
 * would still have produced a cheerful "created" in the tab - only the
 * lists below can tell the difference, because they are rendered from what
 * Core actually loaded.
 */
async function checkCreatedObjectsAppearInHomeAssistant(page, baseUrl, created, issuesList) {
  if (!created.length) {
    console.log("Nothing was created, so there is nothing to look for in Home Assistant.");
    return;
  }
  for (const item of created) {
    console.log(`Looking for "${item.createdName}" in ${item.haWhere}...`);
    try {
      // new URL() rather than string concatenation, so a baseUrl with or
      // without a trailing slash both resolve to the same absolute path.
      const target = new URL(item.haPath, baseUrl).toString();
      await page.goto(target, { waitUntil: "load", timeout: 20000 });
      await page
        .getByText(item.createdName, { exact: false })
        .first()
        .waitFor({ state: "visible", timeout: 20000 });
      console.log(`  confirmed: Home Assistant lists it under ${item.haWhere}.`);
    } catch (err) {
      issuesList.push(
        `"${item.createdName}" was reported as created, but it never appeared in Home ` +
          `Assistant's own ${item.haWhere} list (${err.message}) - the write was accepted but Core ` +
          `did not end up loading it, so the add-on told the user something that is not true.`,
      );
      await saveFailureArtifacts(`ha-create-${item.haPath.split("/")[2]}`);
    }
  }
}

/**
 * Clicks the Automations tab's real "Send test HA notification" button
 * (NotificationChannelsCard.vue) and confirms the exact success message
 * the backend returns on a genuine 2xx from Home Assistant's own API
 * (notification_channels.py's send_test_ha_notification, called through
 * media_server/'s POST /api/notifications/test-ha). This can only
 * succeed with a real Supervisor-issued SUPERVISOR_TOKEN and a real Core
 * instance behind it - there is nothing to mock here, which is exactly
 * why it's worth asserting on in this job specifically.
 */
async function checkHaNotification(frame, issuesList) {
  console.log(
    'Sending a real test notification through Home Assistant\'s own API ("Send test HA notification")...',
  );
  try {
    await frame
      .getByRole("button", { name: "Send test HA notification" })
      .click();
    await frame
      .getByText("Test notification sent to Home Assistant.", {
        exact: false,
      })
      .waitFor({ state: "visible", timeout: 10000 });
    console.log(
      "  confirmed: the add-on's homeassistant_api call reached real Home Assistant Core.",
    );
  } catch (err) {
    issuesList.push(
      `Clicking "Send test HA notification" never showed the expected success message ` +
        `(${err.message}) - the add-on's homeassistant_api integration (its Supervisor-token-backed ` +
        `call into Home Assistant Core) may be broken.`,
    );
  }
}

/**
 * The add-on publishes its own entities (camera_entities.py). This Home
 * Assistant has no MQTT, so the connection sensor arrives as a state written
 * through Core's API with the Supervisor token. Read from the frontend's own
 * copy of Core's states, so it is what a dashboard would show.
 */
async function checkAddonEntities(page, issuesList) {
  const entityId = "binary_sensor.blink_downloader_connected";
  console.log(`Looking for ${entityId} in Home Assistant's states...`);
  try {
    await page.waitForFunction(
      (id) => Boolean(document.querySelector("home-assistant")?.hass?.states?.[id]),
      entityId,
      { timeout: 90000 },
    );
    console.log("  confirmed: the add-on's entity is in Home Assistant.");
  } catch (err) {
    issuesList.push(
      `${entityId} never appeared in Home Assistant (${err.message}) - the add-on's ` +
        `camera entities are not reaching Core.`,
    );
  }
}

/**
 * Home Assistant's OWN Settings > Apps > <add-on> page - not the app's
 * ingress UI at all. Checks Supervisor's own Info, Configuration, and Log
 * tabs for this add-on, the actual surface a real user installs/configures/
 * troubleshoots it through (and the one nothing else in this repo's CI ever
 * renders). Each of the three is independently try/caught - one tab's
 * content going missing shouldn't hide problems on the other two, matching
 * this script's general soft-fail-and-collect design. Navigation and every
 * selector below confirmed by hand against a real running instance (see
 * this file's header comment) - notably, this HA frontend version labels
 * the add-ons section "Apps", not "Add-ons".
 */
async function checkAddonSupervisorTabs(page, baseUrl, addonSlug, addonName, issuesList) {
  console.log(`Checking Home Assistant's own Settings > Apps > "${addonName}" pages...`);
  try {
    await page.goto(baseUrl, { waitUntil: "load", timeout: 15000 });
    await page.waitForURL(/\/home\//, { timeout: 15000 });
    await openSidebarItemByLabel(page, "Settings", /\/config\/dashboard/);
    await page.getByText("Apps", { exact: true }).click();
    await page.waitForURL(/\/config\/apps/, { timeout: 10000 });
    await page.getByText(addonName, { exact: false }).first().click();
    await page.waitForURL((url) => url.pathname.includes(`/config/app/${addonSlug}/info`), {
      timeout: 10000,
    });
  } catch (err) {
    issuesList.push(
      `Could not reach Home Assistant's Settings > Apps > "${addonName}" page at all (${err.message}) - ` +
        `Supervisor's Info/Configuration/Log tab checks were skipped entirely.`,
    );
    return;
  }

  // --- Info tab: already active immediately after the navigation above.
  // "Running" is this add-on's real Supervisor-reported state (set by the
  // "Start the add-on" workflow step, confirmed already up by "start"'s own
  // poll before this script ever runs) - Open Web UI/Stop are real controls
  // wired to this exact add-on slug, not placeholder chrome.
  try {
    await page.getByText("Running", { exact: true }).waitFor({ state: "visible", timeout: 10000 });
    await page.getByRole("button", { name: "Open Web UI" }).waitFor({ state: "visible", timeout: 5000 });
    await page.getByRole("button", { name: "Stop" }).waitFor({ state: "visible", timeout: 5000 });
    console.log("  Info tab: confirmed real running state and controls rendered.");
  } catch (err) {
    issuesList.push(
      `Home Assistant's Settings > Apps > "${addonName}" > Info tab didn't show the expected running ` +
        `state/controls (${err.message}) - Supervisor's own per-app Info page may be broken.`,
    );
  }

  // --- Configuration tab: Supervisor renders this as a real form generated
  // straight from config.yaml's options/schema - asserting on "Blink
  // Username"/"Blink Password" (this add-on's two required credential
  // fields) proves that schema is actually reaching Supervisor's UI intact,
  // not just that *some* form rendered.
  try {
    await page.getByRole("link", { name: "Configuration" }).click();
    await page.waitForURL((url) => url.pathname.includes(`/config/app/${addonSlug}/config`), { timeout: 10000 });
    await page.getByText("Blink Username", { exact: false }).waitFor({ state: "visible", timeout: 10000 });
    await page.getByText("Blink Password", { exact: false }).waitFor({ state: "visible", timeout: 5000 });
    console.log("  Configuration tab: confirmed the real options schema rendered.");
  } catch (err) {
    issuesList.push(
      `Home Assistant's Settings > Apps > "${addonName}" > Configuration tab didn't render the expected ` +
        `options form (${err.message}) - config.yaml's options schema may not be reaching Supervisor's UI.`,
    );
  }

  // --- Log tab: proves Supervisor is genuinely capturing this add-on's
  // container output and Core's frontend can fetch/render it, the same
  // place a real user facing a broken install would look first.
  try {
    await page.getByRole("link", { name: "Log" }).click();
    await page.waitForURL((url) => url.pathname.includes(`/config/app/${addonSlug}/logs`), {
      timeout: 10000,
    });
    // The log viewer takes a moment to stream content in after the tab
    // mounts (confirmed empirically - an immediate check reliably finds
    // nothing, while this same text reliably appears within a few
    // seconds), so this must poll rather than check once.
    await page
      .getByText("blink_downloader", { exact: false })
      .first()
      .waitFor({ state: "visible", timeout: 15000 });
    console.log("  Log tab: confirmed real container log output rendered.");
  } catch (err) {
    issuesList.push(
      `Home Assistant's Settings > Apps > "${addonName}" > Log page never showed real log content ` +
        `(${err.message}) - Supervisor's log capture for this add-on, or Core's own log viewer, may ` +
        `be broken.`,
    );
  }
}

/**
 * The marker this job restarts the add-on around. Written through the real
 * ingress-proxied UI here; read back afterwards by
 * ha_integration_setup.sh's `assert-persisted`, once Supervisor has
 * recreated the container. Together they prove the add-on's /data volume -
 * which holds the bundled PostgreSQL cluster as well as this settings file
 * - genuinely survives the container being replaced, which is the exact
 * transition an *upgrade* puts an existing install through. Nothing else in
 * this repo's CI exercises that: every other suite runs against a
 * first-ever start on an empty volume.
 *
 * Google Drive's own settings are the marker because they are the one
 * persisted setting reachable with no Blink account and no AI provider -
 * the state this job's Home Assistant is necessarily in.
 */
async function writePersistenceMarker(frame, issuesList) {
  try {
    await frame.locator('.app-nav-tab[data-tab="storage"]').click();
    await frame
      .locator('.app-nav-tab.active[data-tab="storage"]')
      .waitFor({ state: "visible", timeout: 5000 });
    const clientId = frame.locator("#gdrive-client-id");
    await clientId.waitFor({ state: "visible", timeout: 10000 });
    await clientId.fill(PERSISTENCE_MARKER);
    await frame.getByRole("button", { name: "Save Setup" }).click();
    await frame
      .getByText("Google Drive settings saved")
      .waitFor({ state: "visible", timeout: 10000 });
    console.log("Wrote the persistence marker through ingress.");
  } catch (err) {
    issuesList.push(
      `could not write the persistence marker through ingress: ${err.message}`,
    );
  }
}

/**
 * Ingress has to proxy more than the HTML shell: every one of the app's own
 * API calls goes back through the same rewritten path. Fetching one from
 * inside the iframe's own origin is the only way to prove that end of it -
 * a page that renders its empty states correctly would look identical if
 * every API call behind it were failing.
 */
async function checkIngressApi(page, issuesList) {
  try {
    const frameUrl = page.frames().find((f) => f.url().includes("hassio_ingress"))?.url();
    if (!frameUrl) {
      issuesList.push("no ingress iframe URL found to call the API against");
      return;
    }
    const root = new URL(frameUrl).pathname.replace(/\/$/, "");

    // One endpoint per backing concern, so a failure says *which* half of
    // the add-on is broken behind a UI that still renders: the clip
    // database, the settings files under /data, the camera-config file the
    // Vehicles and AI tabs share, the Assets tab's own file, and the
    // structured security layer. All
    // are GETs -- this must not mutate anything the persistence marker and
    // the restart assertions downstream depend on.
    //
    // /api/access is the one that answers for Direct Access Sign-In, which
    // this job leaves at its shipped default (on): a request that reached the
    // add-on through Supervisor's ingress proxy must be recognised as ingress
    // (and so never asked to sign in) by the address it arrived from. If that
    // ever stopped holding, every other endpoint below would come back 401
    // too, but this one says why.
    const endpoints = [
      [
        "/api/access",
        (b) => b.login_enabled === true && b.via === "ingress",
        'sign-in on and this request recognised as "ingress"',
      ],
      ["/api/stats", (b) => typeof b.total_count === "number", "total_count"],
      ["/api/clips?limit=1", (b) => Array.isArray(b), "an array of clips"],
      ["/api/cameras", (b) => typeof b === "object" && b !== null, "an object"],
      ["/api/vehicle/settings", (b) => "car_description" in b, "car_description"],
      ["/api/ai/camera-configs", (b) => typeof b === "object" && b !== null, "an object"],
      ["/api/assets", (b) => Array.isArray(b.assets), "an assets array"],
      ["/api/security/stats", (b) => "by_severity" in b, "by_severity"],
      ["/api/storage/archives", (b) => typeof b === "object" && b !== null, "an object"],
    ];

    const results = await page.evaluate(async ({ base, paths }) => {
      const out = [];
      for (const path of paths) {
        try {
          const res = await fetch(`${base}${path}`, { credentials: "include" });
          out.push({ path, status: res.status, body: await res.text() });
        } catch (err) {
          out.push({ path, status: 0, body: String(err) });
        }
      }
      return out;
    }, { base: root, paths: endpoints.map(([path]) => path) });

    for (const [path, validate, expected] of endpoints) {
      const result = results.find((r) => r.path === path);
      if (result.status !== 200) {
        issuesList.push(`GET ${path} through ingress returned ${result.status}`);
        continue;
      }
      let parsed;
      try {
        parsed = JSON.parse(result.body);
      } catch {
        issuesList.push(
          `GET ${path} through ingress returned non-JSON: ${result.body.slice(0, 120)}`,
        );
        continue;
      }
      if (!validate(parsed)) {
        issuesList.push(
          `GET ${path} through ingress returned no ${expected}: ${result.body.slice(0, 120)}`,
        );
      }
    }
    console.log(
      `API reachable through ingress (${endpoints.length} endpoints, ` +
        `each backed by a different subsystem).`,
    );
  } catch (err) {
    issuesList.push(`could not call the app's API through ingress: ${err.message}`);
  }
}

/**
 * The headers and the base-path rewrite the app relies on, as they arrive
 * *after* Home Assistant's ingress proxy has handled the response.
 *
 * Two things this guards, both of which have gone wrong before and
 * neither of which shows up as a broken-looking page:
 *
 *  - The Content-Security-Policy. A missing `worker-src 'self' blob:`
 *    once broke Live View completely: the player's HLS engine (hls.js)
 *    transmuxes HLS segments in a Worker created from a blob: URL, the browser fell
 *    back to script-src, blocked the worker, and the player sat on a
 *    black frame with no error anywhere but the console. Library clips
 *    kept working, because a plain MP4 needs no worker — so the app
 *    looked fine. A proxy that dropped or rewrote this header would
 *    reintroduce exactly that, silently.
 *  - The `__HAROOT__` placeholder in index.html, which _handle_index
 *    substitutes with the real ingress prefix. If that ever stopped
 *    happening the literal would ship to the browser and every relative
 *    API call would resolve against the wrong root.
 */
async function checkAppHeadersThroughIngress(page, issuesList) {
  const REQUIRED_CSP = [
    "default-src 'self'",
    "worker-src 'self' blob:",
    "media-src 'self' blob:",
    "img-src 'self' data: blob:",
  ];
  try {
    const frameUrl = page.frames().find((f) => f.url().includes("hassio_ingress"))?.url();
    if (!frameUrl) {
      issuesList.push("no ingress iframe URL found to check headers against");
      return;
    }
    const root = new URL(frameUrl).pathname.replace(/\/$/, "");
    const probe = await page.evaluate(async (base) => {
      const res = await fetch(`${base}/`, { credentials: "include" });
      return {
        status: res.status,
        csp: res.headers.get("content-security-policy") || "",
        body: (await res.text()).slice(0, 4000),
      };
    }, root);

    if (probe.status !== 200) {
      issuesList.push(`the app's index through ingress returned ${probe.status}`);
      return;
    }
    if (!probe.csp) {
      issuesList.push("no Content-Security-Policy header survived the ingress proxy");
    } else {
      for (const directive of REQUIRED_CSP) {
        if (!probe.csp.includes(directive)) {
          issuesList.push(
            `the CSP through ingress is missing "${directive}" — got: ${probe.csp.slice(0, 200)}`,
          );
        }
      }
    }
    if (probe.body.includes("__HAROOT__")) {
      issuesList.push(
        "index.html still contains the literal __HAROOT__ placeholder, so the " +
          "ingress base path was never substituted",
      );
    }
    console.log("CSP and the ingress base-path rewrite both survive the proxy.");
  } catch (err) {
    issuesList.push(`could not check the app's headers through ingress: ${err.message}`);
  }
}

/**
 * A reload *while sitting on the ingress panel* is the case that breaks
 * differently from a first visit. The first visit is a normal navigation
 * from HA's own sidebar; the reload re-requests the app's HTML at the
 * rewritten /api/hassio_ingress/<token>/ path and every relative asset and
 * API call has to resolve against that prefix rather than the server root.
 * Getting the base path wrong is silent on the first load (the sidebar
 * click supplies the prefix) and only shows up here, as a blank frame or
 * an app that renders but whose data never arrives.
 *
 * This is also the closest thing to what a user does after the add-on
 * restarts underneath them, which happens on every update.
 */
async function checkIngressSurvivesReload(page, slug, issuesList) {
  try {
    await page.reload({ waitUntil: "load", timeout: 30000 });
    await page.waitForURL((url) => url.pathname.includes(slug), { timeout: 15000 });

    const frame = await waitForIngressFrame(page);
    if (!frame) {
      issuesList.push("no ingress iframe came back after reloading the panel");
      return;
    }
    // The sidebar shell alone proves the HTML resolved; a tab's own content
    // proves the JS bundle and its API calls resolved through the prefix too.
    await frame
      .locator(".app-nav-tab[data-tab='library']")
      .waitFor({ state: "visible", timeout: 20000 });
    await frame.locator('.app-nav-tab[data-tab="library"]').click();
    await frame
      .locator("#page-library")
      .getByText(TAB_CHECKS.library.loadedText, { exact: false })
      .first()
      .waitFor({ state: "visible", timeout: 20000 });
    console.log("Ingress panel survives a reload at its rewritten URL.");
  } catch (err) {
    issuesList.push(
      `the ingress panel did not come back after a reload: ${err.message}`,
    );
  }
}

/** The iframe is created by HA's frontend after the panel route resolves,
 *  so it is not present the instant the navigation settles. */
async function waitForIngressFrame(page) {
  for (let attempt = 0; attempt < 30; attempt += 1) {
    const frame = page.frames().find((f) => f.url().includes("hassio_ingress"));
    if (frame) return frame;
    await page.waitForTimeout(500);
  }
  return null;
}
