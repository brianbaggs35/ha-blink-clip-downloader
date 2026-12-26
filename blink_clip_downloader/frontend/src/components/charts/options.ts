import { chartInk } from './palette'

/** Options for a bar or line chart with a time axis. */
export function axisOptions(
  dark: boolean,
  { stacked = false, legend = false, format = String as (value: number) => string } = {},
) {
  const ink = chartInk(dark)
  return {
    maintainAspectRatio: false,
    animation: false as const,
    interaction: { mode: 'index' as const, intersect: false },
    plugins: {
      legend: {
        display: legend,
        position: 'bottom' as const,
        labels: { color: ink.text, usePointStyle: true, boxWidth: 8, boxHeight: 8 },
      },
      tooltip: {
        callbacks: {
          label: (item: { dataset: { label?: string }; parsed: { y: number } }) =>
            `${item.dataset.label}: ${format(item.parsed.y)}`,
        },
      },
    },
    scales: {
      x: {
        stacked,
        grid: { display: false },
        border: { color: ink.grid },
        ticks: { color: ink.text, maxRotation: 0, autoSkipPadding: 12 },
      },
      y: {
        stacked,
        beginAtZero: true,
        grid: { color: ink.grid },
        border: { display: false },
        ticks: { color: ink.text, maxTicksLimit: 4, callback: (value: number | string) => format(Number(value)) },
      },
    },
  }
}

/** Options for a doughnut whose legend is written out beside it. */
export function ringOptions(format: (value: number) => string) {
  return {
    maintainAspectRatio: false,
    animation: false as const,
    cutout: '70%',
    plugins: {
      legend: { display: false },
      tooltip: { callbacks: { label: (item: { parsed: number }) => format(item.parsed) } },
    },
  }
}

/** Options for a small trend line with no axes, legend or tooltip. */
export const SPARK_OPTIONS = {
  maintainAspectRatio: false,
  animation: false as const,
  events: [],
  plugins: { legend: { display: false }, tooltip: { enabled: false } },
  scales: { x: { display: false }, y: { display: false, beginAtZero: true } },
  elements: { point: { radius: 0 } },
}
