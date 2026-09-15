type Props<T extends string> = {
  options: readonly T[];
  value: T;
  onChange: (value: T) => void;
};

const SegmentedControl = <T extends string>({
  options,
  value,
  onChange,
}: Props<T>) => (
  <div className="inline-flex overflow-hidden rounded-md border border-gray-300 text-sm">
    {options.map((option) => (
      <button
        key={option}
        type="button"
        onClick={() => onChange(option)}
        className={`px-3 py-1 capitalize ${
          option === value
            ? "bg-blue-600 text-white"
            : "bg-white text-gray-700 hover:bg-gray-100"
        }`}
      >
        {option}
      </button>
    ))}
  </div>
);

export default SegmentedControl;
