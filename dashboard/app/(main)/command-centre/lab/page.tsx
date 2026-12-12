// app/(main)/command-centre/lab/page.tsx — Nexus Simulation Lab.
//
// NEW IN THE TARGET, not ported from a source baseline: a React port of the proving-ground
// skill's lab-console.html. Read-only. The server reads the lab snapshot here, behind the
// dashboard session that proxy.ts requires for every /command-centre page, and hands it to
// the client. There is no API route: the boards rule (G2) forbids new ones. The client can
// also open a run pack from this computer; it writes nothing and starts nothing.
// Kiosk: /command-centre/lab?view=operations-centre&screen=<1-6>.

import { Suspense } from "react";

import { Lab } from "@/components/lab/Lab";
import { getLabSnapshot } from "@/lib/lab/source";

export const dynamic = "force-dynamic";

export default async function LabPage() {
  const snap = await getLabSnapshot();
  return (
    <Suspense fallback={null}>
      <Lab snap={snap} />
    </Suspense>
  );
}
