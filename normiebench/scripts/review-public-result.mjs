import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { createInterface } from "node:readline/promises";
import { stdin, stdout } from "node:process";
import { validateResult } from "../worker.js";

const endpoint = "https://normiebench.com/results";

async function main() {
  const [file, flag, ...unexpected] = process.argv.slice(2);
  if (!file || (flag && flag !== "--send") || unexpected.length) {
    throw new Error("Usage: node scripts/review-public-result.mjs <payload.json> [--send]");
  }
  const bytes = await readFile(file);
  if (bytes.length > 100_000) throw new Error("The public payload exceeds the API size limit");
  const payload = JSON.parse(new TextDecoder("utf-8", {fatal:true}).decode(bytes));
  const errors = validateResult(payload);
  if (errors.length) throw new Error("Public API validation failed\n" + errors.join("\n"));
  process.stdout.write(bytes);
  console.log("\n\nDestination " + endpoint);
  console.log("Payload SHA-256 " + createHash("sha256").update(bytes).digest("hex"));
  if (!flag) return;
  if (!stdin.isTTY || !stdout.isTTY) throw new Error("Submission requires an interactive terminal");
  const terminal = createInterface({input:stdin, output:stdout});
  let answer;
  try {
    answer = await terminal.question("Type SEND to submit exactly the bytes above: ");
  } finally {
    terminal.close();
  }
  if (answer !== "SEND") return;
  const response = await fetch(endpoint, {method:"POST", body:bytes, redirect:"error",
    headers:{"Content-Type":"application/json"}, signal:AbortSignal.timeout(30_000)});
  const reply = await response.text();
  console.log("Receiver status " + response.status);
  console.log(reply);
  if (!response.ok) process.exitCode = 1;
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
