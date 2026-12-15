import { NextResponse } from "next/server";

// The language model's name for the note above the chat, before the first answer (it names it
// afterwards too). Read from the chat API's /health, which names it without debug mode; the name
// is shown next to every answer, so it is no secret. No sign-in needed (the note shows before it);
// nothing but the name is passed on, and nothing when the chat API is not set or does not answer.
export const dynamic = "force-dynamic";

export const modelFromHealth = (body: unknown): string | null => {
  const model = (body as { model?: unknown } | null)?.model;
  return typeof model === "string" && /^[\w.:/@+-]{1,80}$/.test(model) ? model : null;
};

export async function GET() {
  const base = process.env.SPOT_CHAT_API;
  if (!base) return NextResponse.json({ model: null }, { headers: { "Cache-Control": "no-store" } });
  try {
    const response = await fetch(`${base}/health`, { signal: AbortSignal.timeout(3_000) });
    const model = response.ok ? modelFromHealth(await response.json().catch(() => null)) : null;
    return NextResponse.json({ model }, { headers: { "Cache-Control": "public, max-age=300" } });
  } catch {
    return NextResponse.json({ model: null }, { headers: { "Cache-Control": "no-store" } });
  }
}
