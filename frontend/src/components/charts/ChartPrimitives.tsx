import type { ReactNode } from 'react';
import {
  Bar,
  BarChart as RechartsBarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart as RechartsLineChart,
  Pie,
  PieChart as RechartsPieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/common/States';
import { formatPercent } from '@/utils/format';

export const CHART_COLORS = ['#3b6fd4', '#7c5cd6', '#0f9d76', '#d99324', '#dc5b5b', '#64748b'];

export interface SeriesDef {
  key: string;
  name: string;
  color?: string;
}

interface ChartCardProps {
  title: string;
  description?: string;
  empty?: boolean;
  emptyLabel?: string;
  children: ReactNode;
  className?: string;
  action?: ReactNode;
}

export function ChartCard({
  title,
  description,
  empty = false,
  emptyLabel,
  children,
  className,
  action,
}: ChartCardProps) {
  return (
    <Card className={className}>
      <CardHeader className="flex-row items-start justify-between space-y-0 gap-2 pb-2">
        <div>
          <CardTitle>{title}</CardTitle>
          {description && <CardDescription className="mt-1">{description}</CardDescription>}
        </div>
        {action}
      </CardHeader>
      <CardContent className="h-[280px] pt-2">
        {empty ? (
          <EmptyState title={emptyLabel ?? 'No chart data'} description="The backend returned no values for this chart." />
        ) : (
          <div className="h-full w-full">{children}</div>
        )}
      </CardContent>
    </Card>
  );
}

const axisStyle = { fontSize: 11, fill: '#64748b' };
const tooltipStyle = {
  borderRadius: 6,
  border: '1px solid #e2e8f0',
  boxShadow: '0 4px 12px rgb(15 23 42 / 0.08)',
  fontSize: 12,
};

export function SimpleBarChart({
  data,
  xKey,
  series,
  height = '100%',
  percent = false,
  stacked = false,
}: {
  data: Array<Record<string, unknown>>;
  xKey: string;
  series: SeriesDef[];
  height?: string | number;
  percent?: boolean;
  stacked?: boolean;
}) {
  return (
    <div style={{ width: '100%', height }}>
      <ResponsiveContainer width="100%" height="100%">
        <RechartsBarChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: -16 }} barCategoryGap="22%">
          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
          <XAxis dataKey={xKey} tick={axisStyle} axisLine={false} tickLine={false} interval={0} />
          <YAxis
            tick={axisStyle}
            axisLine={false}
            tickLine={false}
            tickFormatter={(value: number) => (percent ? formatPercent(value, 0) : String(value))}
            domain={percent ? [0, 1] : [0, 'auto']}
          />
          <Tooltip
            contentStyle={tooltipStyle}
            formatter={(value: number, name: string) => [
              percent ? formatPercent(Number(value)) : new Intl.NumberFormat('en-US').format(Number(value)),
              name,
            ]}
          />
          {series.length > 1 && <Legend wrapperStyle={{ fontSize: 11 }} />}
          {series.map((item, index) => (
            <Bar
              key={item.key}
              dataKey={item.key}
              name={item.name}
              fill={item.color ?? CHART_COLORS[index % CHART_COLORS.length]}
              stackId={stacked ? 'stack' : undefined}
              radius={stacked ? 0 : [3, 3, 0, 0]}
              maxBarSize={48}
            />
          ))}
        </RechartsBarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function TrendChart({
  data,
  xKey,
  series,
}: {
  data: Array<Record<string, unknown>>;
  xKey: string;
  series: SeriesDef[];
}) {
  return (
    <ResponsiveContainer width="100%" height="100%">
      <RechartsLineChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: -16 }}>
        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
        <XAxis dataKey={xKey} tick={axisStyle} axisLine={false} tickLine={false} />
        <YAxis tick={axisStyle} axisLine={false} tickLine={false} />
        <Tooltip contentStyle={tooltipStyle} />
        {series.length > 1 && <Legend wrapperStyle={{ fontSize: 11 }} />}
        {series.map((item, index) => (
          <Line
            key={item.key}
            type="monotone"
            dataKey={item.key}
            name={item.name}
            stroke={item.color ?? CHART_COLORS[index % CHART_COLORS.length]}
            strokeWidth={2}
            dot={{ r: 3 }}
            activeDot={{ r: 5 }}
          />
        ))}
      </RechartsLineChart>
    </ResponsiveContainer>
  );
}

export function DonutChart({
  data,
  nameKey = 'name',
  dataKey = 'value',
}: {
  data: Array<Record<string, unknown>>;
  nameKey?: string;
  dataKey?: string;
}) {
  return (
    <ResponsiveContainer width="100%" height="100%">
      <RechartsPieChart>
        <Pie
          data={data}
          dataKey={dataKey}
          nameKey={nameKey}
          cx="50%"
          cy="50%"
          innerRadius="48%"
          outerRadius="72%"
          paddingAngle={2}
          labelLine={false}
        >
          {data.map((entry, index) => (
            <Cell key={String(entry[nameKey])} fill={CHART_COLORS[index % CHART_COLORS.length]} />
          ))}
        </Pie>
        <Tooltip contentStyle={tooltipStyle} formatter={(value: number) => new Intl.NumberFormat('en-US').format(Number(value))} />
        <Legend wrapperStyle={{ fontSize: 11 }} />
      </RechartsPieChart>
    </ResponsiveContainer>
  );
}

/** Grouped bars comparing one percentage metric across strategies. */
export function ComparisonChart({
  data,
  valueKey,
}: {
  data: Array<Record<string, unknown>>;
  valueKey: string;
}) {
  return (
    <ResponsiveContainer width="100%" height="100%">
      <RechartsBarChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: -16 }} barCategoryGap="30%">
        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
        <XAxis dataKey="strategy" tick={axisStyle} axisLine={false} tickLine={false} />
        <YAxis
          tick={axisStyle}
          axisLine={false}
          tickLine={false}
          domain={[0, 1]}
          tickFormatter={(value: number) => formatPercent(value, 0)}
        />
        <Tooltip contentStyle={tooltipStyle} formatter={(value: number) => formatPercent(Number(value))} />
        <Bar dataKey={valueKey} name={valueKey} fill="#3b6fd4" radius={[3, 3, 0, 0]} maxBarSize={64} />
      </RechartsBarChart>
    </ResponsiveContainer>
  );
}
