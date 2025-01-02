import { DateRangePicker, Range, RangeKeyDict } from "react-date-range";

interface DateRangePickerModalProps {
  show: boolean;
  dateRange: Range;
  onClose: () => void;
  onConfirm: (updatedRange: Range) => void;
  onDateChange: (ranges: RangeKeyDict) => void;
}

const DateRangePickerModal = ({
  show,
  dateRange,
  onClose,
  onConfirm,
  onDateChange,
}: DateRangePickerModalProps) => {
  return show ? (
    <div
      className="fixed inset-0 bg-gray-900 bg-opacity-50 flex justify-center items-center z-50"
      onClick={onClose}
    >
      <div
        className="bg-white p-6 rounded-lg shadow-lg"
        onClick={(e) => e.stopPropagation()}
      >
        <DateRangePicker
          ranges={[dateRange]}
          onChange={onDateChange}
          moveRangeOnFirstSelection={false}
          months={2}
          direction="horizontal"
          weekStartsOn={1}
        />
        <div className="flex justify-end mt-4">
          <button
            className="bg-red-500 text-white px-4 py-2 rounded mr-2"
            onClick={onClose}
          >
            Cancel
          </button>
          <button
            className="bg-green-500 text-white px-4 py-2 rounded"
            onClick={() => onConfirm(dateRange)}
          >
            Confirm
          </button>
        </div>
      </div>
    </div>
  ) : null;
};

export default DateRangePickerModal;
