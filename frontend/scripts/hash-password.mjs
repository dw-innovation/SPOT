// Prints the scrypt hash of a password for CREDENTIALS ("user:scrypt:<salt>:<hex>").
// Usage: node scripts/hash-password.mjs   (reads the password from stdin)
import { randomBytes, scryptSync } from "node:crypto";

let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => (input += chunk));
process.stdin.on("end", () => {
  const password = input.replace(/\r?\n$/, "");
  if (!password) {
    console.error("no password on stdin");
    process.exit(1);
  }
  const salt = randomBytes(16).toString("hex");
  console.log(`scrypt:${salt}:${scryptSync(password, salt, 32).toString("hex")}`);
});
