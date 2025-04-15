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

const randomColor = () => `hsl(${Math.floor(Math.random() * 360)}, 70%, 50%)`;

interface LineChartProps {
  data: { date: string; type: string; count: number }[];
}

const LineChart = ({ data }: LineChartProps) => {
  const labels = [...new Set(data.map((d) => d.date))];
  const errorTypes = [...new Set(data.map((d) => d.type))];

  // Create one dataset per error type
  const datasets = errorTypes.map((type) => {
    return {
      label: type,
      data: labels.map((date) => {
        const entry = data.find((d) => d.date === date && d.type === type);
        return entry ? entry.count : 0;
      }),
      fill: false,
      borderColor: randomColor(), // Optional: random or custom colors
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
          label: (tooltipItem: any) => `${tooltipItem.raw} errors`,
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
