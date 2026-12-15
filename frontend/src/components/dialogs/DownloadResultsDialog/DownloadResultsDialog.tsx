import { Button } from "@/components/ui/button";
import useStrings from "@/lib/contexts/useStrings";
import { saveResultsToFile, trackAction } from "@/lib/utils";
import useGlobalStore from "@/stores/useGlobalStore";

import Dialog from "../Dialog";

const DIALOG_NAME = "downloadResults";

const DownloadDialog = () => {
  const toggleDialog = useGlobalStore((state) => state.toggleDialog);
  const {
    downloadDialogTitle,
    downloadDialogDescription,
    downloadDialogInfo,
    downloadDialogAsGeoJSONButton,
    downloadDialogAsKMLButton,
  } = useStrings();

  const handleSaveClick = (format: "geojson" | "kml" | "geojson-tags") => {
    trackAction("click", "downloadResults", format);
    saveResultsToFile(format);
    toggleDialog(DIALOG_NAME);
  };

  return (
    <Dialog
      dialogName={DIALOG_NAME}
      dialogTitle={downloadDialogTitle()}
      dialogDescription={downloadDialogDescription()}
    >
      {downloadDialogInfo()}
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => handleSaveClick("geojson")}>
          {downloadDialogAsGeoJSONButton()}
        </Button>
        <Button onClick={() => handleSaveClick("kml")}>
          {downloadDialogAsKMLButton()}
        </Button>
        <Button onClick={() => handleSaveClick("geojson-tags")}>
          GeoJSON with raw OSM tags
        </Button>
      </div>
    </Dialog>
  );
};

export default DownloadDialog;
