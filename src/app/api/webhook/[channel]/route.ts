import { NextRequest, NextResponse } from "next/server";
import { routeChannelPayload } from "@/lib/adapters";
import type { ChannelType } from "@/lib/types";

const ALLOWED_CHANNELS = new Set<ChannelType>(["web", "telegram", "rcs"]);

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ channel: string }> },
) {
  const { channel } = await context.params;
  const normalized = channel.toLowerCase() as ChannelType;
  if (!ALLOWED_CHANNELS.has(normalized)) {
    return NextResponse.json(
      { error: `Unsupported channel '${channel}'. Expected web, telegram, or rcs.` },
      { status: 404 },
    );
  }

  let body: Record<string, unknown>;
  try {
    body = (await request.json()) as Record<string, unknown>;
  } catch {
    return NextResponse.json({ error: "Invalid JSON body." }, { status: 400 });
  }

  try {
    const trace = routeChannelPayload(normalized, body);
    return NextResponse.json(trace, { status: 200 });
  } catch (error) {
    const message = error instanceof Error ? error.message : "Failed to parse channel payload.";
    return NextResponse.json({ error: message }, { status: 400 });
  }
}
