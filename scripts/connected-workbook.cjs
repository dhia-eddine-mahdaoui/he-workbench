const { readFileSync } = require("node:fs");
const { workbookManager } = require("@microsoft/connected-workbooks");

async function writeWorkbook() {
    const { queryMashup, rows } = JSON.parse(readFileSync(0, "utf8"));
    const workbook = await workbookManager.generateSingleQueryWorkbook(
        { queryMashup, refreshOnOpen: false, queryName: "Enrolments" },
        { data: rows, config: { promoteHeaders: true } },
    );
    process.stdout.write(Buffer.from(await workbook.arrayBuffer()));
}

writeWorkbook().catch(error => {
    console.error(error.message);
    process.exitCode = 1;
});
