import { NextResponse } from "next/server";

/**
 * A route's JSON body, or the 400 to answer instead. Before, a body
 * that was not JSON threw inside the route and became an unrecorded 500.
 */
export const readJsonObject = async (
  req: Request,
  { maxBytes }: { maxBytes?: number } = {}
): Promise<
  { ok: true; data: Record<string, unknown> } | { ok: false; response: NextResponse }
> => {
  let data: unknown;
  try {
    const text = await req.text();
    // A body above the route's limit is refused before it is parsed.
    if (maxBytes !== undefined && new TextEncoder().encode(text).length > maxBytes) {
      return {
        ok: false,
        response: NextResponse.json(
          {
            status: "error",
            errorType: "payloadTooLarge",
            message: `payloadTooLarge: the request body is larger than ${maxBytes} bytes`,
          },
          { status: 413 }
        ),
      };
    }
    data = JSON.parse(text);
  } catch {
    data = undefined;
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    return {
      ok: false,
      response: NextResponse.json(
        {
          status: "error",
          errorType: "badRequest",
          message: "badRequest: the request body must be a JSON object",
        },
        { status: 400 }
      ),
    };
  }
  return { ok: true, data: data as Record<string, unknown> };
};
