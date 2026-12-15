// Runs once when the server starts. A junk, zero or negative LOG_DISK_LIMIT (or retention or timeout setting) stops the start:
// every store has a disk limit, and a wrong one must not silently mean "no limit").
export async function register() {
  if (process.env.NEXT_RUNTIME === "nodejs") {
    const { parseDiskLimit } = await import("@/lib/diskLimit");
    parseDiskLimit(process.env.LOG_DISK_LIMIT);
    // junk retention and timeout settings stop the start too, as the disk limit does
    const { checkStartSettings } = await import("@/lib/db");
    checkStartSettings();
  }
}
