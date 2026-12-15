import Button from "@/components/ui/Button";
import { downloadBlob, toCSV } from "@/lib/download";

type Props = {
  data: Record<string, unknown>[];
  filename?: string;
};

const DownloadData = ({ data, filename = "data.csv" }: Props) => (
  <Button
    variant="secondary"
    disabled={!data || data.length === 0}
    onClick={() =>
      downloadBlob(new Blob([toCSV(data)], { type: "text/csv" }), filename)
    }
  >
    CSV
  </Button>
);

export default DownloadData;
