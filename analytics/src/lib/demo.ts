// Demo data (decision N of the Lodestar plan): records written by demo/demoData.mjs carry `demo: true`.
// The dashboard and the downloads say so wherever they show or export one.
export const DEMO_NOTE = "DEMO DATA";

export const demoNoticeText = (count: number): string =>
  count > 0
    ? `${DEMO_NOTE}: ${count} synthetic records of this database are invented demo records (marked demo: true), not what real users did.`
    : "";
