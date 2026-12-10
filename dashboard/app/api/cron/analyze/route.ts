// app/api/cron/analyze/route.ts — weekly scheduled analysis (disabled)
// Callers must send Authorization: Bearer CRON_SECRET
export const dynamic = "force-dynamic";

import { NextRequest, NextResponse } from "next/server";
import { createHash, timingSafeEqual } from "node:crypto";

export async function GET(req: NextRequest): Promise<NextResponse> {
  // Verify Vercel cron secret. Fail closed when it is unset: the old comparison against
  // `Bearer ${process.env.CRON_SECRET}` accepted the literal "Bearer undefined".
  const secret = (process.env.CRON_SECRET ?? "").trim();
  const auth = req.headers.get("authorization") ?? "";
  if (
    !secret ||
    !timingSafeEqual(
      createHash("sha256").update(auth).digest(),
      createHash("sha256").update(`Bearer ${secret}`).digest(),
    )
  ) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  // Analysis needs a Claude subscription login on the server, which the hosted
  // dashboard does not have, so nothing is started.
  return NextResponse.json({
    disabled: true,
    skipped: true,
    reason: "Weekly analysis is disabled by the subscription-only policy. No analysis was started.",
  });
}
