"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { authHeaders, getUser } from "@/lib/auth";

interface BuildItem {
  job_id: string;
  tool_id: string;
  github_url: string;
  tool_name: string;
  job_status: "pending" | "running" | "success" | "failed";
  current_step: string | null;
  error_msg: string | null;
  created_at: string;
  finished_at: string | null;
}

const STEP_LABELS: Record<string, string> = {
  clone_and_analyze:   "分析仓库",
  detect_requirements: "检测依赖",
  generate_dockerfile: "生成 Dockerfile",
  generate_guide:      "生成简介",
  build_and_verify:    "构建镜像",
  build_retry:         "修复重试",
};

function repoSlug(url: string): string {
  try {
    const parts = new URL(url).pathname.split("/").filter(Boolean);
    return parts.slice(0, 2).join("/");
  } catch {
    return url;
  }
}

function timeAgo(iso: string): string {
  const secs = Math.floor((Date.now() - new Date(iso).getTime()) / 1000);
  if (secs < 60) return "刚刚";
  if (secs < 3600) return `${Math.floor(secs / 60)} 分钟前`;
  if (secs < 86400) return `${Math.floor(secs / 3600)} 小时前`;
  return `${Math.floor(secs / 86400)} 天前`;
}

function StatusBadge({ status, step }: { status: BuildItem["job_status"]; step: string | null }) {
  if (status === "success") {
    return (
      <span className="inline-flex items-center gap-1.5 bg-green-900/50 text-green-300 text-xs px-2.5 py-1 rounded-full font-medium">
        <span className="w-1.5 h-1.5 rounded-full bg-green-400" />
        构建成功
      </span>
    );
  }
  if (status === "failed") {
    return (
      <span className="inline-flex items-center gap-1.5 bg-red-900/50 text-red-300 text-xs px-2.5 py-1 rounded-full font-medium">
        <span className="w-1.5 h-1.5 rounded-full bg-red-400" />
        构建失败
      </span>
    );
  }
  const stepLabel = step ? (STEP_LABELS[step] ?? step) : status === "running" ? "启动中..." : "排队中";
  return (
    <span className="inline-flex items-center gap-1.5 bg-blue-900/50 text-blue-300 text-xs px-2.5 py-1 rounded-full font-medium">
      <span className="w-1.5 h-1.5 rounded-full bg-blue-400 animate-pulse" />
      {status === "pending" ? "排队中" : stepLabel}
    </span>
  );
}

export default function MyBuildsPage() {
  const router = useRouter();
  const [items, setItems] = useState<BuildItem[] | null>(null);
  const [rebuilding, setRebuilding] = useState<string | null>(null);

  useEffect(() => {
    if (!getUser()) { router.push("/login"); return; }
    load();
  }, [router]);

  // Refresh every 5s while there are active builds
  useEffect(() => {
    const hasActive = items?.some((i) => i.job_status === "pending" || i.job_status === "running");
    if (!hasActive) return;
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, [items]);

  async function load() {
    try {
      const res = await fetch("/api/tools/my-builds", { headers: authHeaders() });
      if (res.status === 401) { router.push("/login"); return; }
      if (!res.ok) return;
      if (!res.headers.get("content-type")?.includes("application/json")) return;
      setItems(await res.json());
    } catch {}
  }

  async function handleRebuild(githubUrl: string) {
    setRebuilding(githubUrl);
    try {
      const res = await fetch("/api/tools/build", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ github_url: githubUrl }),
      });
      if (!res.ok) return;
      const data = await res.json();
      router.push(`/build/${data.job_id}?tool_id=${data.tool_id}`);
    } finally {
      setRebuilding(null);
    }
  }

  const activeCount = items?.filter((i) => i.job_status === "pending" || i.job_status === "running").length ?? 0;

  return (
    <div className="max-w-3xl mx-auto px-4 py-10">
      <div className="flex items-center justify-between mb-8">
        <div>
          <h1 className="text-2xl font-bold">我的构建记录</h1>
          {activeCount > 0 && (
            <p className="text-sm text-blue-400 mt-1">
              {activeCount} 个构建正在进行中，页面每 5 秒自动刷新
            </p>
          )}
        </div>
        <a
          href="/"
          className="text-sm bg-blue-600 hover:bg-blue-700 text-white px-4 py-2 rounded-lg transition-colors"
        >
          + 新建构建
        </a>
      </div>

      {items === null && (
        <div className="flex items-center justify-center py-20">
          <div className="w-6 h-6 border-2 border-blue-500 border-t-transparent rounded-full animate-spin" />
        </div>
      )}

      {items?.length === 0 && (
        <div className="text-center py-20 text-gray-500">
          <p className="text-4xl mb-4">🔧</p>
          <p className="text-lg mb-2">还没有构建记录</p>
          <p className="text-sm mb-6">去首页搜索或粘贴 GitHub 链接，一键构建你的第一个工具</p>
          <a href="/" className="text-blue-400 hover:text-blue-300 underline text-sm">前往首页</a>
        </div>
      )}

      {items && items.length > 0 && (
        <div className="space-y-3">
          {items.map((item) => (
            <div
              key={item.job_id}
              className="bg-gray-900 border border-gray-800 rounded-xl p-5 hover:border-gray-700 transition-colors"
            >
              <div className="flex items-start justify-between gap-4">
                <div className="flex-1 min-w-0">
                  {/* Tool name + repo */}
                  <div className="flex items-center gap-2 mb-1 flex-wrap">
                    <span className="font-medium text-white truncate">{item.tool_name}</span>
                    <StatusBadge status={item.job_status} step={item.current_step} />
                  </div>
                  <a
                    href={item.github_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-xs text-gray-500 hover:text-gray-400 transition-colors"
                  >
                    {repoSlug(item.github_url)} ↗
                  </a>

                  {/* Error message */}
                  {item.job_status === "failed" && item.error_msg && (
                    <p className="mt-2 text-xs text-red-400 line-clamp-2 bg-red-900/20 rounded px-2 py-1.5">
                      {item.error_msg}
                    </p>
                  )}
                </div>

                {/* Time */}
                <span className="text-xs text-gray-600 shrink-0 mt-0.5">
                  {timeAgo(item.created_at)}
                </span>
              </div>

              {/* Action buttons */}
              <div className="flex gap-2 mt-4">
                {(item.job_status === "pending" || item.job_status === "running") && (
                  <a
                    href={`/build/${item.job_id}?tool_id=${item.tool_id}`}
                    className="text-xs bg-blue-900/50 hover:bg-blue-900 text-blue-300 px-3 py-1.5 rounded-lg transition-colors"
                  >
                    查看进度
                  </a>
                )}
                {item.job_status === "success" && (
                  <a
                    href={`/tools/${item.tool_id}`}
                    className="text-xs bg-green-900/50 hover:bg-green-900 text-green-300 px-3 py-1.5 rounded-lg transition-colors"
                  >
                    立即体验 →
                  </a>
                )}
                {item.job_status === "failed" && (
                  <button
                    onClick={() => handleRebuild(item.github_url)}
                    disabled={rebuilding === item.github_url}
                    className="text-xs bg-gray-700 hover:bg-gray-600 disabled:opacity-50 text-gray-200 px-3 py-1.5 rounded-lg transition-colors"
                  >
                    {rebuilding === item.github_url ? "提交中..." : "重新构建"}
                  </button>
                )}
                <a
                  href={`/build/${item.job_id}?tool_id=${item.tool_id}`}
                  className="text-xs text-gray-600 hover:text-gray-400 px-3 py-1.5 transition-colors"
                >
                  查看日志
                </a>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
