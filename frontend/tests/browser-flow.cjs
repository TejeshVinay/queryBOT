const assert = require("node:assert/strict");
const { readFile } = require("node:fs/promises");
const { chromium } = require(process.env.QB_PLAYWRIGHT_MODULE || "playwright");

async function main() {
  const [base, workspace, source] = process.argv.slice(2);
  const browser = await chromium.launch({ executablePath: process.env.QB_CHROMIUM_EXECUTABLE });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(10_000);
    await page.goto(base);
    await page.getByLabel("Access token").fill("fixture:fixture:alice");
    await page.getByLabel("Workspace ID").fill(workspace);
    await page.getByRole("button", { name: "Connect", exact: true }).click();
    await page.getByLabel("Investigation source").selectOption(source);
    await page.getByLabel("Question", { exact: true }).fill("How many alerts are there?");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await page.getByText("There are four alerts.", { exact: false }).waitFor();
    await page.getByRole("cell", { name: "4", exact: true }).waitFor();

    const csvPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download CSV" }).click();
    const csv = await csvPromise;
    assert.equal((await readFile(await csv.path(), "utf8")).trim(), "total\r\n4");

    const xlsxPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download Excel" }).click();
    const xlsx = await xlsxPromise;
    assert.equal(xlsx.suggestedFilename(), "query-result.xlsx");
    assert.equal((await readFile(await xlsx.path())).subarray(0, 2).toString(), "PK");
    await page.getByRole("button", { name: "Chart", exact: true }).click();
    const chartPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download chart PNG" }).click();
    const chart = await chartPromise;
    assert.equal(chart.suggestedFilename(), "query-chart.png");
    assert.equal((await readFile(await chart.path())).subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
    await page.getByRole("button", { name: "Save as report" }).click();
    const reports = page.getByRole("region", { name: "Saved reports" });
    await reports.getByLabel("Report title").fill("Alert count");
    await reports.getByRole("button", { name: "Save report", exact: true }).click();
    await reports.getByRole("heading", { name: "Alert count" }).waitFor();
    await reports.getByRole("button", { name: "Refresh report" }).click();
    await reports.getByRole("cell", { name: "4", exact: true }).waitFor();
    const dashboards = reports.getByRole("region", { name: "Report dashboards" });
    await dashboards.getByLabel("Dashboard title").fill("Alert overview");
    await dashboards.getByRole("checkbox", { name: "Alert count" }).check();
    await dashboards.getByRole("button", { name: "Create dashboard" }).click();
    await dashboards.getByRole("heading", { name: "Alert overview" }).waitFor();
    await dashboards.getByRole("cell", { name: "4", exact: true }).waitFor();
    await page.getByRole("button", { name: "Close saved reports" }).click();

    await page.getByRole("button", { name: "Knowledge", exact: true }).click();
    await page.getByRole("button", { name: "Business documents", exact: true }).click();
    const documents = page.getByRole("region", { name: "Business documents" });
    await documents.getByLabel("Document title").fill("Fixture review policy");
    await documents.getByLabel("Document provenance").fill("Browser fixture manual");
    await documents.getByLabel("Document text").fill("Escalation requires a reviewer check.");
    await documents.getByRole("button", { name: "Save document draft" }).click();
    await documents.getByRole("button", { name: "Publish Fixture review policy" }).click();
    await documents.getByRole("button", { name: "Fixture review policy", exact: true }).click();
    await documents.getByText("Escalation requires a reviewer check.").waitFor();
    await page.getByRole("button", { name: "Business glossary", exact: true }).click();
    const glossary = page.getByRole("region", { name: "Business glossary" });
    await glossary.getByLabel("Glossary entry type").selectOption("value_mapping");
    await glossary.getByLabel("Name", { exact: true }).fill("Account labels");
    await glossary.getByLabel("Definition", { exact: true }).fill("Meaning of stored account codes");
    await glossary.getByLabel("Table", { exact: true }).fill("alerts");
    await glossary.getByLabel("Column", { exact: true }).fill("account");
    await glossary.getByLabel("Stored values and meanings as JSON").fill('{"A":"Card account"}');
    await glossary.getByLabel("Source of definition").fill("Fixture glossary");
    await glossary.getByRole("button", { name: "Save draft" }).click();
    await glossary.getByRole("button", { name: "Publish Account labels" }).click();
    await glossary.getByText("Card account", { exact: true }).waitFor();

    await page.getByRole("button", { name: "Grouping Rules", exact: true }).click();
    await page.getByRole("button", { name: "Import Excel", exact: true }).click();
    const workbookPromise = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download example workbook" }).click();
    const workbook = await workbookPromise;
    await page.getByLabel("Excel rule configuration").setInputFiles({
      name: workbook.suggestedFilename(),
      mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      buffer: await readFile(await workbook.path()),
    });
    await page.getByRole("button", { name: "Import workbook" }).click();
    await page.getByRole("button", { name: "Start rule draft" }).click();

    const workbench = page.getByRole("region", { name: "Grouping workbench" });
    await workbench.getByLabel("Table", { exact: true }).fill("alerts");
    await workbench.getByLabel("Unique record ID column").fill("id");
    await workbench.getByLabel("Grouping columns, separated by commas").fill("account");
    await workbench.getByLabel("Missing grouping values").selectOption("exclude");
    await workbench.getByLabel("Minimum members").fill("2");
    await workbench.getByRole("button", { name: "Save rule draft" }).click();
    await workbench.getByRole("button", { name: "Validate rule" }).click();
    await workbench.getByText("3 of 4 eligible records grouped (75%)").waitFor();
    await workbench.getByLabel("Review reason").fill("Fixture coverage verified");
    await workbench.getByRole("button", { name: "Approve rule" }).click();
    await workbench.getByRole("button", { name: "Execute approved rule" }).click();
    const result = page.getByRole("region", { name: "Grouping result" });
    await result.getByRole("button", { name: "Remove 1", exact: true }).click();
    await page.getByRole("dialog").getByLabel("Reason for decision").fill("Reviewed record one");
    await result.getByRole("button", { name: "Confirm removal" }).click();
    await result.getByText("2 of 4 eligible records grouped (50%)").waitFor();
    await result.getByText("2 eligible records outside groups").click();
    await result.getByText("1 · Removed in review").waitFor();
    await workbench.getByLabel("Review reason").fill("Remaining records approved");
    await result.getByRole("button", { name: "Approve grouping" }).click();
    await result.getByText("approved", { exact: true }).waitFor();
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
