import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

type ScoreChartProps = {
  data: { name: string; score: number }[];
};

export default function ScoreChart({ data }: ScoreChartProps) {
  return (
    <div className="crt-chart-display">
      <ResponsiveContainer width="100%" height={Math.max(222, data.length * 40 + 50)}>
        <BarChart data={data} layout="vertical" margin={{ left: 4, right: 14, top: 8, bottom: 8 }}>
          <CartesianGrid stroke="rgba(255, 182, 56, 0.2)" horizontal={false} />
          <XAxis
            type="number"
            domain={[0, 100]}
            tick={{ fill: "var(--crt-muted)", fontSize: 11, fontFamily: "Chivo Mono, Consolas, monospace" }}
            axisLine={{ stroke: "var(--crt-muted)" }}
            tickLine={{ stroke: "var(--crt-muted)" }}
          />
          <YAxis
            type="category"
            dataKey="name"
            tickFormatter={(name: string) => name.length > 10 ? name.slice(0, 9) + "…" : name}
            width={84}
            tick={{ fill: "var(--crt-bright)", fontSize: 12, fontFamily: "Chivo Mono, Consolas, monospace" }}
            axisLine={{ stroke: "var(--crt-muted)" }}
            tickLine={{ stroke: "var(--crt-muted)" }}
          />
          <Tooltip
            cursor={{ fill: "rgba(255, 182, 56, 0.12)" }}
            contentStyle={{
              background: "var(--crt)",
              border: "1px solid var(--crt-muted)",
              color: "var(--crt-bright)",
              fontFamily: "Chivo Mono, Consolas, monospace",
              fontSize: 12,
              borderRadius: 2,
            }}
          />
          <Bar isAnimationActive={false} maxBarSize={36} dataKey="score" fill="var(--phosphor)" radius={[0, 2, 2, 0]} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
