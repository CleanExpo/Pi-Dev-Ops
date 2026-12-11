// app/(main)/command-centre/lab/page.tsx — Nexus Simulation Lab.
//
// NEW IN THE TARGET, not ported from a source baseline: a React port of the proving-ground
// skill's lab-console.html. Read-only: it polls the session-gated /api/command-centre/lab
// and can open a run pack from this computer; it writes nothing and starts nothing.
// Kiosk: /command-centre/lab?view=operations-centre&screen=<1-6>.

import { Suspense } from "react";

import { Lab } from "@/components/lab/Lab";

export const dynamic = "force-dynamic";

export default function LabPage() {
  return (
    <Suspense fallback={null}>
      <Lab />
    </Suspense>
  );
}
