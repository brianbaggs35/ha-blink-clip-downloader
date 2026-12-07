// Opens an add-on's ingress panel from Home Assistant's sidebar.
//
// Home Assistant's sidebar markup is not a stable interface, and it moved under
// this job once already: a plain click on the visible label ("Blink Clips")
// started timing out because the element Playwright hit at the label's position
// was the list item's own host (`ha-list-item-button#sidebar-panel-<slug>`), not
// the label, and a launch-screen overlay (`#ha-launch-screen.removing`) sat on
// top for the first moments after login. So this
//   1. waits for the launch screen to be gone, and
//   2. tries the click targets from the most to the least specific, accepting
//      the first one that really navigates to the panel, and
//   3. reports what every attempt said when none does.
// Each attempt is a real click on something a person could click; only the last
// is forced, and it still has to change the URL to count.

const ATTEMPT_MS = 8000;
const NAVIGATE_MS = 8000;

/**
 * @param {import("playwright").Page} page a page already logged in to Home Assistant
 * @param {string} slug the add-on's panel slug, e.g. "local_blink_clip_downloader"
 * @param {string} title the panel's title in the sidebar, e.g. "Blink Clips"
 * @returns {Promise<void>} resolves once the URL is on the panel
 */
export async function openSidebarPanel(page, slug, title) {
  await page
    .locator("#ha-launch-screen")
    .waitFor({ state: "detached", timeout: 30000 })
    .catch(() => {
      // Not every Home Assistant version has it, and one that keeps it hidden
      // rather than removed is handled by the click's own actionability checks.
    });

  const onPanel = (url) => url.pathname.includes(slug);
  const attempts = [
    ["the sidebar item", () => page.locator(`#sidebar-panel-${slug}`).click({ timeout: ATTEMPT_MS })],
    ["the label text", () => page.getByText(title, { exact: true }).click({ timeout: ATTEMPT_MS })],
    [
      "the panel link",
      () => page.locator(`a[href="/${slug}"]`).first().click({ timeout: ATTEMPT_MS }),
    ],
    [
      "the sidebar item, forced",
      () => page.locator(`#sidebar-panel-${slug}`).click({ force: true, timeout: ATTEMPT_MS }),
    ],
  ];

  const failures = [];
  for (const [name, click] of attempts) {
    try {
      await click();
      await page.waitForURL(onPanel, { timeout: NAVIGATE_MS });
      console.log(`Opened the "${title}" panel by clicking ${name}.`);
      return;
    } catch (err) {
      failures.push(`${name}: ${String(err.message).split("\n")[0]}`);
    }
  }
  throw new Error(
    `Could not open the "${title}" sidebar panel (/${slug}):\n  ${failures.join("\n  ")}`,
  );
}

/**
 * Opens one of Home Assistant's own sidebar items (Settings, Apps, ...) by its
 * label, with the same overlay wait and fallbacks as `openSidebarPanel`.
 *
 * @param {import("playwright").Page} page a page already logged in to Home Assistant
 * @param {string} label the item's visible label, e.g. "Settings"
 * @param {RegExp} urlPattern what the URL's path looks like once it is open
 * @returns {Promise<void>} resolves once the URL matches
 */
export async function openSidebarItemByLabel(page, label, urlPattern) {
  await page
    .locator("#ha-launch-screen")
    .waitFor({ state: "detached", timeout: 30000 })
    .catch(() => {});
  const attempts = [
    ["the label text", () => page.getByText(label, { exact: true }).click({ timeout: ATTEMPT_MS })],
    [
      "the list item",
      () =>
        page
          .locator("ha-list-item-button", { hasText: label })
          .first()
          .click({ timeout: ATTEMPT_MS }),
    ],
    [
      "the list item, forced",
      () =>
        page
          .locator("ha-list-item-button", { hasText: label })
          .first()
          .click({ force: true, timeout: ATTEMPT_MS }),
    ],
  ];
  const failures = [];
  for (const [name, click] of attempts) {
    try {
      await click();
      await page.waitForURL((url) => urlPattern.test(url.pathname), { timeout: NAVIGATE_MS });
      return;
    } catch (err) {
      failures.push(`${name}: ${String(err.message).split("\n")[0]}`);
    }
  }
  throw new Error(`Could not open the "${label}" sidebar item:\n  ${failures.join("\n  ")}`);
}
