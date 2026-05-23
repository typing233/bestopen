"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import {
  Server,
  Hammer,
  ListTodo,
  HeartPulse,
  Trophy,
  RefreshCw,
} from "lucide-react";
import { authHeaders } from "@/lib/auth";

interface ContainerInfo {
  id: string;
  name: string;
  status: string;
  health: string;
  mem_mb: number;
  cpu_percent: number;
}

interface ContainerStats {
  running_containers: number;
  db_running_sessions: number;
  total_mem_mb: number;
  total_cpu_percent: number;
  containers: ContainerInfo[];
}

interface BuildStats {
  total: number;
  success: number;
  failed: number;
  running: number;
  pending: number;
  success_rate: number;
  daily: Record<string, { success: number; failed: number; total: number }>;
}

interface PopularTool {
  id: string;
  name: string;
  category: string | null;
  usage_count: number;
  last_used_at: string | null;
}

interface QueueStats {
  build_queue_pending: number;
  default_queue_pending: number;
  active_tasks: { worker: string; task: string; id: string; started: number | null }[];
  reserved_tasks: number;
  workers_online: number;
  error?: string;
}

interface HealthStats {
  status?: string;
  message?: string;
  last_check?: string;
  healthy: number;
  unhealthy: number;
  restarted: number;
  expired: number;
  oom_killed: number;
  high_memory: number;
  total_sessions?: number;
}

function StatCard({
  icon: Icon,
  iconColor,
  label,
  value,
  subtitle,
}: {
  icon: React.ComponentType<{ className?: string }>;
  iconColor: string;
  label: string;
  value: string | number;
  subtitle: string;
}) {
  return (
    <div className="bg-gray-800 border border-gray-700 rounded-xl p-5">
      <div className="flex items-center gap-3 mb-2">
        <Icon className={`w-5 h-5 ${iconColor}`} />
        <span className="text-sm text-gray-400">{label}</span>
      </div>
      <p className="text-2xl font-bold">{value}</p>
      <p className="text-xs text-gray-500 mt-1">{subtitle}</p>
    </div>
  );
}

function DailyBuildChart({ daily }: { daily: BuildStats["daily"] }) {
  const entries = Object.entries(daily).slice(-7);
  if (entries.length === 0) {
    return <p className="text-gray-500 text-sm text-center py-8">暂无近期构建数据</p>;
  }

  const maxTotal = Math.max(...entries.map(([, d]) => d.total), 1);

  return (
    <div className="flex items-end gap-2 h-40">
      {entries.map(([date, data]) => {
        const successH = (data.success / maxTotal) * 100;
        const failedH = (data.failed / maxTotal) * 100;
        return (
          <div key={date} className="flex-1 flex flex-col items-center gap-1">
            <div className="w-full flex flex-col justify-end h-32 gap-0.5">
              {data.failed > 0 && (
                <div
                  className="w-full bg-red-500 rounded-t-sm min-h-[2px]"
                  style={{ height: `${failedH}%` }}
                  title={`失败: ${data.failed}`}
                />
              )}
              {data.success > 0 && (
                <div
                  className="w-full bg-green-500 rounded-t-sm min-h-[2px]"
                  style={{ height: `${successH}%` }}
                  title={`成功: ${data.success}`}
                />
              )}
            </div>
            <span className="text-xs text-gray-500">{date}</span>
          </div>
        );
      })}
    </div>
  );
}

function ContainerList({ containers }: { containers: ContainerInfo[] }) {
  if (containers.length === 0) {
    return <p className="text-gray-500 text-sm text-center py-4">暂无运行中容器</p>;
  }

  const maxMem = Math.max(...containers.map((c) => c.mem_mb), 1);

  return (
    <div className="space-y-2 max-h-64 overflow-y-auto">
      {containers.map((c) => (
        <div key={c.id} className="flex items-center gap-3 text-sm">
          <span
            className={`w-2 h-2 rounded-full shrink-0 ${
              c.health === "healthy" ? "bg-green-400" : c.status === "running" ? "bg-yellow-400" : "bg-red-400"
            }`}
          />
          <span className="truncate flex-1 text-gray-300" title={c.name}>
            {c.name}
          </span>
          <span className="text-gray-500 w-16 text-right">{c.mem_mb}MB</span>
          <div className="w-16">
            <div className="h-1.5 bg-gray-700 rounded-full overflow-hidden">
              <div
                className="h-full bg-blue-500 rounded-full"
                style={{ width: `${Math.min((c.mem_mb / maxMem) * 100, 100)}%` }}
              />
            </div>
          </div>
          <span className="text-gray-500 w-14 text-right">{c.cpu_percent}%</span>
        </div>
      ))}
    </div>
  );
}

function QueueDetail({ queue }: { queue: QueueStats }) {
  if (queue.error) {
    return <p className="text-yellow-400 text-sm">队列服务不可用: {queue.error}</p>;
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between text-sm">
        <span className="text-gray-400">构建队列等待</span>
        <span className="font-medium">{queue.build_queue_pending}</span>
      </div>
      <div className="flex items-center justify-between text-sm">
        <span className="text-gray-400">默认队列等待</span>
        <span className="font-medium">{queue.default_queue_pending}</span>
      </div>
      <div className="flex items-center justify-between text-sm">
        <span className="text-gray-400">预留任务</span>
        <span className="font-medium">{queue.reserved_tasks}</span>
      </div>
      {queue.active_tasks.length > 0 && (
        <div className="pt-2 border-t border-gray-700">
          <p className="text-xs text-gray-500 mb-2">活跃任务:</p>
          <div className="flex flex-wrap gap-1.5">
            {queue.active_tasks.map((t) => (
              <span
                key={t.id}
                className="text-xs bg-blue-900/40 text-blue-300 border border-blue-800 px-2 py-0.5 rounded-md"
                title={`Worker: ${t.worker}`}
              >
                {t.task}
              </span>
            ))}
          </div>
        </div>
      )}
      {queue.active_tasks.length === 0 && (
        <p className="text-gray-500 text-xs">当前无活跃任务</p>
      )}
    </div>
  );
}

function PopularToolsList({ tools }: { tools: PopularTool[] }) {
  const [expanded, setExpanded] = useState(false);
  const displayed = expanded ? tools : tools.slice(0, 10);

  if (tools.length === 0) {
    return <p className="text-gray-500 text-sm text-center py-4">暂无工具使用数据</p>;
  }

  const CATEGORY_COLORS: Record<string, string> = {
    web: "bg-blue-900/40 text-blue-300",
    cli: "bg-purple-900/40 text-purple-300",
    api: "bg-cyan-900/40 text-cyan-300",
    tool: "bg-orange-900/40 text-orange-300",
    game: "bg-pink-900/40 text-pink-300",
  };

  return (
    <div className="space-y-2">
      {displayed.map((tool, idx) => (
        <div key={tool.id} className="flex items-center gap-3 text-sm">
          <span className="text-gray-500 w-5 text-right font-mono text-xs">{idx + 1}</span>
          <span className="truncate flex-1 text-gray-200">{tool.name}</span>
          {tool.category && (
            <span
              className={`text-xs px-1.5 py-0.5 rounded ${
                CATEGORY_COLORS[tool.category] || "bg-gray-700 text-gray-300"
              }`}
            >
              {tool.category}
            </span>
          )}
          <span className="text-gray-400 font-medium">{tool.usage_count}</span>
        </div>
      ))}
      {tools.length > 10 && (
        <button
          onClick={() => setExpanded(!expanded)}
          className="text-xs text-blue-400 hover:text-blue-300 mt-2"
        >
          {expanded ? "收起" : `展开更多 (${tools.length - 10})`}
        </button>
      )}
    </div>
  );
}

function LoadingSkeleton() {
  return (
    <div className="space-y-6 animate-pulse">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        {[1, 2, 3, 4].map((i) => (
          <div key={i} className="bg-gray-800 border border-gray-700 rounded-xl p-5 h-28" />
        ))}
      </div>
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-gray-800 border border-gray-700 rounded-xl p-5 h-64" />
        <div className="bg-gray-800 border border-gray-700 rounded-xl p-5 h-64" />
      </div>
    </div>
  );
}

export default function AdminDashboard() {
  const [containers, setContainers] = useState<ContainerStats | null>(null);
  const [builds, setBuilds] = useState<BuildStats | null>(null);
  const [popularTools, setPopularTools] = useState<PopularTool[]>([]);
  const [queue, setQueue] = useState<QueueStats | null>(null);
  const [health, setHealth] = useState<HealthStats | null>(null);
  const [lastRefresh, setLastRefresh] = useState<Date | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const abortRef = useRef<AbortController | null>(null);

  const fetchData = useCallback(async (endpoint: string) => {
    try {
      const res = await fetch(`/api/admin/stats/${endpoint}`, {
        headers: authHeaders(),
        signal: abortRef.current?.signal,
      });
      if (res.ok) return await res.json();
    } catch {
      // silent failure — retain last state
    }
    return null;
  }, []);

  const fetchFast = useCallback(async () => {
    const [c, q, h] = await Promise.all([
      fetchData("containers"),
      fetchData("queue"),
      fetchData("health-monitor"),
    ]);
    if (c) setContainers(c);
    if (q) setQueue(q);
    if (h) setHealth(h);
    setLastRefresh(new Date());
  }, [fetchData]);

  const fetchSlow = useCallback(async () => {
    const [b, t] = await Promise.all([
      fetchData("builds"),
      fetchData("popular-tools"),
    ]);
    if (b) setBuilds(b);
    if (t) setPopularTools(t);
  }, [fetchData]);

  const fetchAll = useCallback(async () => {
    setRefreshing(true);
    abortRef.current = new AbortController();
    await Promise.all([fetchFast(), fetchSlow()]);
    setRefreshing(false);
  }, [fetchFast, fetchSlow]);

  useEffect(() => {
    fetchAll();

    const fastInterval = setInterval(() => {
      abortRef.current = new AbortController();
      fetchFast();
    }, 15000);

    const slowInterval = setInterval(() => {
      abortRef.current = new AbortController();
      fetchSlow();
    }, 60000);

    return () => {
      clearInterval(fastInterval);
      clearInterval(slowInterval);
      abortRef.current?.abort();
    };
  }, [fetchAll, fetchFast, fetchSlow]);

  if (!containers && !builds && !queue && !health) {
    return <LoadingSkeleton />;
  }

  return (
    <section className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold">系统监控</h1>
        <div className="flex items-center gap-3">
          {lastRefresh && (
            <span className="text-xs text-gray-500">
              {lastRefresh.toLocaleTimeString("zh-CN")}
            </span>
          )}
          <button
            onClick={fetchAll}
            disabled={refreshing}
            className="text-gray-400 hover:text-white disabled:opacity-50 transition-colors"
            title="手动刷新"
          >
            <RefreshCw className={`w-4 h-4 ${refreshing ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <StatCard
          icon={Server}
          iconColor="text-blue-400"
          label="容器状态"
          value={containers?.running_containers ?? 0}
          subtitle={`CPU ${containers?.total_cpu_percent ?? 0}% / MEM ${containers?.total_mem_mb ?? 0}MB`}
        />
        <StatCard
          icon={Hammer}
          iconColor="text-green-400"
          label="构建成功率"
          value={builds ? `${builds.success_rate}%` : "-"}
          subtitle={builds ? `共 ${builds.total} 次，成功 ${builds.success}，失败 ${builds.failed}` : "加载中"}
        />
        <StatCard
          icon={ListTodo}
          iconColor="text-purple-400"
          label="任务队列"
          value={`${queue?.active_tasks?.length ?? 0} 进行中`}
          subtitle={`待处理: ${(queue?.build_queue_pending ?? 0) + (queue?.default_queue_pending ?? 0)} / Worker: ${queue?.workers_online ?? 0}`}
        />
        <StatCard
          icon={HeartPulse}
          iconColor="text-red-400"
          label="健康状态"
          value={health?.healthy ?? 0}
          subtitle={`异常 ${health?.unhealthy ?? 0} / OOM ${health?.oom_killed ?? 0} / 高内存 ${health?.high_memory ?? 0}`}
        />
      </div>

      {/* Detail Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Left column */}
        <div className="space-y-4">
          {/* Build trend chart */}
          <div className="bg-gray-800 border border-gray-700 rounded-xl p-5">
            <h3 className="text-sm font-medium text-gray-300 mb-4">近 7 天构建趋势</h3>
            {builds ? (
              <DailyBuildChart daily={builds.daily} />
            ) : (
              <p className="text-gray-500 text-sm text-center py-8">加载中...</p>
            )}
            {builds && (
              <div className="flex items-center gap-4 mt-3 text-xs text-gray-500">
                <span className="flex items-center gap-1">
                  <span className="w-2.5 h-2.5 bg-green-500 rounded-sm" /> 成功
                </span>
                <span className="flex items-center gap-1">
                  <span className="w-2.5 h-2.5 bg-red-500 rounded-sm" /> 失败
                </span>
                {builds.running > 0 && (
                  <span className="text-yellow-400">构建中: {builds.running}</span>
                )}
                {builds.pending > 0 && (
                  <span className="text-gray-400">等待中: {builds.pending}</span>
                )}
              </div>
            )}
          </div>

          {/* Popular tools */}
          <div className="bg-gray-800 border border-gray-700 rounded-xl p-5">
            <div className="flex items-center gap-2 mb-4">
              <Trophy className="w-4 h-4 text-yellow-400" />
              <h3 className="text-sm font-medium text-gray-300">热门工具排行</h3>
            </div>
            <PopularToolsList tools={popularTools} />
          </div>
        </div>

        {/* Right column */}
        <div className="space-y-4">
          {/* Container list */}
          <div className="bg-gray-800 border border-gray-700 rounded-xl p-5">
            <h3 className="text-sm font-medium text-gray-300 mb-4">
              运行中容器
              {containers && containers.running_containers > 0 && (
                <span className="ml-2 text-xs text-gray-500">({containers.running_containers})</span>
              )}
            </h3>
            <ContainerList containers={containers?.containers ?? []} />
          </div>

          {/* Queue detail */}
          <div className="bg-gray-800 border border-gray-700 rounded-xl p-5">
            <div className="flex items-center gap-2 mb-4">
              <ListTodo className="w-4 h-4 text-purple-400" />
              <h3 className="text-sm font-medium text-gray-300">Hermes 队列详情</h3>
            </div>
            {queue ? (
              <QueueDetail queue={queue} />
            ) : (
              <p className="text-gray-500 text-sm">加载中...</p>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
