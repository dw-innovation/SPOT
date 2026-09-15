import { useState } from "react";
import { DateRangePicker, Range, RangeKeyDict } from "react-date-range";
import Button from "@/components/ui/Button";

interface DateRangePickerModalProps {
  dateRange: Range;
  onClose: () => void;
  onConfirm: (updatedRange: Range) => void;
}

// Mount this only while open so the pending selection resets every time.
const DateRangePickerModal = ({
  dateRange,
  onClose,
  onConfirm,
}: DateRangePickerModalProps) => {
  const [pending, setPending] = useState<Range>(dateRange);

  const handleDateChange = ({ selection }: RangeKeyDict) => {
    if (selection) setPending({ ...dateRange, ...selection });
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-gray-900/50"
      onClick={onClose}
    >
      <div
        className="rounded-lg bg-white p-6 shadow-lg"
        onClick={(e) => e.stopPropagation()}
      >
        <DateRangePicker
          ranges={[pending]}
          onChange={handleDateChange}
          moveRangeOnFirstSelection={false}
          months={2}
          direction="horizontal"
          weekStartsOn={1}
          maxDate={new Date()}
        />
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => onConfirm(pending)}>Apply</Button>
        </div>
      </div>
    </div>
  );
};

export default DateRangePickerModal;
