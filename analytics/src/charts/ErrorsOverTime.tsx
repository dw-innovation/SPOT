import { Line } from "react-chartjs-2";
import {
  Chart as ChartJS,
  LineElement,
  CategoryScale,
  LinearScale,
  PointElement,
  Tooltip,
  Legend,
} from "chart.js";

ChartJS.register(
  LineElement,
  CategoryScale,
  LinearScale,
  PointElement,
  Tooltip,
  Legend
);

// Deterministic colour per series so lines don't reshuffle on every render.
const colorFor = (label: string) => {
  let hash = 0;
  for (const ch of label) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return `hsl(${hash % 360}, 70%, 45%)`;
};

interface LineChartProps {
  data: {
    date: string;
    type: string;
    count: number;
    severity: "info" | "error";
  }[];
}

const LineChart = ({ data }: LineChartProps) => {
  const labels = [...new Set(data.map((d) => d.date))];
  const errorTypes = [...new Set(data.map((d) => d.type))];

  // Create one dataset per error type
  const datasets = errorTypes.map((type) => {
    const severity = data.find((d) => d.type === type)?.severity;
    return {
      label: type,
      data: labels.map((date) =>
        data
          .filter((d) => d.date === date && d.type === type)
          .reduce((sum, d) => sum + d.count, 0)
      ),
      fill: false,
      borderColor: colorFor(type),
      borderDash: severity === "info" ? [6, 4] : undefined,
      backgroundColor: "rgba(0, 0, 0, 0.05)",
      tension: 0.3,
    };
  });

  const chartData = {
    labels,
    datasets,
  };

  const options = {
    responsive: true,
    plugins: {
      legend: { display: true, position: "top" as const },
      tooltip: {
        callbacks: {
          // eslint-disable-next-line @typescript-eslint/no-explicit-any
          label: (tooltipItem: any) =>
            `${tooltipItem.dataset.label}: ${tooltipItem.raw}`,
        },
      },
    },
    scales: {
      x: { title: { display: true, text: "Date" } },
      y: {
        title: { display: true, text: "Number of Errors" },
        beginAtZero: true,
      },
    },
  };

  return <Line data={chartData} options={options} />;
};

export default LineChart;
