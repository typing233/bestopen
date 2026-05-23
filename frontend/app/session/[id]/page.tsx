"use client";

import { use, useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { authHeaders } from "@/lib/auth";

interface SessionStatus {
  id: string;
  tool_id: string;
  access_url: string | null;
  status: string;
  expires_at: string | null;
  seconds_remaining: number | null;
  renewal_count: number;
}

interface ToolInfo {
  name: string;
  description: string | null;
  github_url: string;
  star_count: number | null;
  quickstart_md: string | null;
}

const MAX_RENEWALS = 3;
const STARTUP_TIMEOUT_MS = 3 * 60 * 1000; // 3 minutes

const STAGES: { maxSecs: number; label: string }[] = [
  { maxSecs: 6,   label: "正在启动容器..." },
  { maxSecs: 18,  label: "初始化运行环境..." },
  { maxSecs: 40,  label: "加载应用依赖..." },
  { maxSecs: 70,  label: "等待服务响应..." },
  { maxSecs: 9999, label: "服务加载中，请耐心等待..." },
];

function getStageLabel(elapsed: number): string {
  return STAGES.find((s) => elapsed < s.maxSecs)?.label ?? "服务加载中...";
}

// Non-linear progress: fast at start, asymptotically approaches ~95%
function getProgress(elapsed: number, timeoutSecs: number): number {
  const pct = elapsed / timeoutSecs;
  return Math.min(Math.round((1 - Math.exp(-3 * pct)) * 95), 95);
}

function formatTime(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export default function SessionPage({ params }: { params: Promise<{ id: string }> }) {
  const { id: sessionId } = use(params);
  const router = useRouter();

  const [session, setSession] = useState<SessionStatus | null>(null);
  const [tool, setTool] = useState<ToolInfo | null>(null);
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);
  const [serviceReady, setServiceReady] = useState(false);
  const [startupError, setStartupError] = useState(false);
  const [elapsedSecs, setElapsedSecs] = useState(0);
  const [showQuickstart, setShowQuickstart] = useState(false);

  const startTimeRef = useRef<number>(Date.now());
  const pollingRef = useRef<boolean>(true);

  // Load session + tool info
  useEffect(() => {
    async function load() {
      const res = await fetch(`/api/sessions/${sessionId}/status`);
      if (!res.ok) { router.push("/"); return; }
      const data: SessionStatus = await res.json();
      setSession(data);
      setSecondsLeft(data.seconds_remaining ?? null);

      if (data.tool_id) {
        const toolRes = await fetch(`/api/tools/${data.tool_id}`);
        if (toolRes.ok) setTool(await toolRes.json());
      }

      if (data.access_url) {
        startTimeRef.current = Date.now();
        pollService(data.access_url);
      }
    }
    load();
    return () => { pollingRef.current = false; };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId]);

  // Elapsed timer while waiting
  useEffect(() => {
    if (serviceReady || startupError) return;
    const id = setInterval(() => {
      setElapsedSecs(Math.floor((Date.now() - startTimeRef.current) / 1000));
    }, 500);
    return () => clearInterval(id);
  }, [serviceReady, startupError]);

  // Countdown timer during active session
  useEffect(() => {
    if (!serviceReady || secondsLeft === null) return;
    const id = setInterval(() => {
      setSecondsLeft((prev) => {
        if (prev === null || prev <= 0) { clearInterval(id); return 0; }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(id);
  }, [serviceReady, secondsLeft]);

  // Poll session status every 30s
  useEffect(() => {
    const id = setInterval(async () => {
      const res = await fetch(`/api/sessions/${sessionId}/status`);
      if (!res.ok) return;
      const data: SessionStatus = await res.json();
      setSession(data);
      if (data.status === "expired" || data.status === "destroyed") router.push("/");
    }, 30_000);
    return () => clearInterval(id);
  }, [sessionId, router]);

  async function pollService(url: string) {
    const deadline = Date.now() + STARTUP_TIMEOUT_MS;
    while (pollingRef.current && Date.now() < deadline) {
      try {
        const res = await fetch(url, { method: "HEAD", signal: AbortSignal.timeout(3000) });
        if (res.ok) {
          setServiceReady(true);
          return;
        }
      } catch {
        // not ready yet
      }
      await new Promise((r) => setTimeout(r, 2000));
    }
    if (pollingRef.current) setStartupError(true);
  }

  const handleRetry = useCallback(() => {
    if (!session?.access_url) return;
    setStartupError(false);
    setElapsedSecs(0);
    startTimeRef.current = Date.now();
    pollingRef.current = true;
    pollService(session.access_url);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session]);

  async function handleRenew() {
    const res = await fetch(`/api/sessions/${sessionId}/renew`, {
      method: "POST",
      headers: authHeaders(),
    });
    if (!res.ok) return;
    const data = await res.json();
    setSession((prev) => prev ? { ...prev, renewal_count: data.renewal_count } : prev);
    setSecondsLeft(30 * 60);
  }

  async function handleDestroy() {
    if (!confirm("确定要结束此会话吗？")) return;
    await fetch(`/api/sessions/${sessionId}`, { method: "DELETE", headers: authHeaders() });
    router.push("/");
  }

  if (!session) {
    return (
      <div className="flex items-center justify-center min-h-screen bg-gray-950">
        <div className="w-8 h-8 border-2 border-blue-500 border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }

  const isExpiringSoon = secondsLeft !== null && secondsLeft < 300;
  const progress = getProgress(elapsedSecs, STARTUP_TIMEOUT_MS / 1000);

  // ── Loading / Error state ────────────────────────────────────────────────
  if (!serviceReady) {
    return (
      <div className="flex flex-col min-h-screen bg-gray-950 text-white">
        {/* Minimal top bar */}
        <div className="flex items-center justify-between px-5 py-3 border-b border-gray-800">
          <button
            onClick={() => router.push("/")}
            className="text-sm text-gray-400 hover:text-white transition-colors"
          >
            ← 返回首页
          </button>
          <button
            onClick={handleDestroy}
            className="text-sm text-gray-500 hover:text-red-400 transition-colors"
          >
            取消会话
          </button>
        </div>

        {/* Center card */}
        <div className="flex-1 flex items-center justify-center px-4">
          <div className="w-full max-w-md">
            {startupError ? (
              /* Error state */
              <div className="bg-gray-900 border border-gray-700 rounded-2xl p-8 text-center">
                <div className="text-4xl mb-4">⏱</div>
                <h2 className="text-xl font-semibold mb-2">启动超时</h2>
                <p className="text-gray-400 text-sm mb-6">
                  服务未能在 3 分钟内完成启动。可能是应用依赖较重或首次启动需要更长时间。
                </p>
                <div className="flex gap-3 justify-center">
                  <button
                    onClick={handleRetry}
                    className="bg-blue-600 hover:bg-blue-700 text-white px-5 py-2 rounded-lg text-sm font-medium transition-colors"
                  >
                    重新等待
                  </button>
                  <button
                    onClick={() => router.push("/")}
                    className="bg-gray-700 hover:bg-gray-600 text-white px-5 py-2 rounded-lg text-sm transition-colors"
                  >
                    返回首页
                  </button>
                </div>
              </div>
            ) : (
              /* Loading state */
              <div className="bg-gray-900 border border-gray-800 rounded-2xl p-8">
                {/* Tool info */}
                {tool ? (
                  <div className="mb-6">
                    <div className="flex items-start justify-between gap-3 mb-2">
                      <h2 className="text-xl font-semibold leading-tight">{tool.name}</h2>
                      {tool.star_count != null && (
                        <span className="text-sm text-yellow-400 whitespace-nowrap mt-0.5">
                          ★ {tool.star_count.toLocaleString()}
                        </span>
                      )}
                    </div>
                    {tool.description && (
                      <p className="text-sm text-gray-400 leading-relaxed line-clamp-3">
                        {tool.description}
                      </p>
                    )}
                    <a
                      href={tool.github_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-xs text-blue-400 hover:text-blue-300 mt-2 inline-block"
                    >
                      GitHub ↗
                    </a>
                  </div>
                ) : (
                  <div className="mb-6 h-16 bg-gray-800 rounded-lg animate-pulse" />
                )}

                {/* Divider */}
                <div className="border-t border-gray-800 mb-5" />

                {/* Stage message + spinner */}
                <div className="flex items-center gap-3 mb-4">
                  <div className="w-5 h-5 border-2 border-blue-500 border-t-transparent rounded-full animate-spin shrink-0" />
                  <span className="text-sm text-gray-300">{getStageLabel(elapsedSecs)}</span>
                </div>

                {/* Progress bar */}
                <div className="bg-gray-800 rounded-full h-1.5 mb-3 overflow-hidden">
                  <div
                    className="h-full bg-blue-500 rounded-full transition-all duration-1000 ease-out"
                    style={{ width: `${progress}%` }}
                  />
                </div>

                <div className="flex justify-between text-xs text-gray-500">
                  <span>已等待 {elapsedSecs} 秒</span>
                  <span>典型启动时间 30–90 秒</span>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    );
  }

  // ── Active session ────────────────────────────────────────────────────────
  return (
    <div className="flex flex-col h-screen bg-gray-950">
      {/* Top bar */}
      <div className="flex items-center justify-between px-4 py-2 bg-gray-900 border-b border-gray-700 shrink-0">
        <div className="flex items-center gap-4 min-w-0">
          {tool && (
            <span className="text-sm font-medium truncate">{tool.name}</span>
          )}
          {session.access_url && (
            <a
              href={session.access_url}
              target="_blank"
              rel="noopener noreferrer"
              className="text-xs text-blue-400 hover:text-blue-300 shrink-0"
            >
              新标签打开 ↗
            </a>
          )}
        </div>

        <div className="flex items-center gap-3 shrink-0">
          {secondsLeft !== null && (
            <span className={`text-sm font-mono ${isExpiringSoon ? "text-red-400 animate-pulse" : "text-gray-400"}`}>
              {formatTime(secondsLeft)}
            </span>
          )}
          {session.renewal_count < MAX_RENEWALS && (
            <button
              onClick={handleRenew}
              className="text-xs bg-gray-700 hover:bg-gray-600 text-gray-200 px-3 py-1 rounded transition-colors"
            >
              续期 ({MAX_RENEWALS - session.renewal_count} 次剩余)
            </button>
          )}
          {tool?.quickstart_md && (
            <button
              onClick={() => setShowQuickstart((v) => !v)}
              className="text-xs bg-gray-700 hover:bg-gray-600 text-gray-200 px-3 py-1 rounded transition-colors"
            >
              快速开始
            </button>
          )}
          <button
            onClick={handleDestroy}
            className="text-xs bg-red-900 hover:bg-red-800 text-red-200 px-3 py-1 rounded transition-colors"
          >
            结束会话
          </button>
        </div>
      </div>

      {/* Expiry warning */}
      {isExpiringSoon && secondsLeft !== null && secondsLeft > 0 && (
        <div className="bg-red-900/30 border-b border-red-800 px-4 py-2 text-red-300 text-sm text-center shrink-0">
          会话将在 {formatTime(secondsLeft)} 后自动结束。
          {session.renewal_count < MAX_RENEWALS && (
            <button onClick={handleRenew} className="ml-2 underline">立即续期</button>
          )}
        </div>
      )}

      {/* Quick start drawer */}
      {showQuickstart && tool?.quickstart_md && (
        <div className="bg-gray-800 border-b border-gray-700 p-4 max-h-48 overflow-y-auto shrink-0">
          <div className="prose prose-invert prose-sm max-w-none text-gray-300
            prose-headings:text-gray-100 prose-h2:text-sm prose-h3:text-xs
            prose-p:my-1 prose-ul:my-1 prose-li:my-0.5
            prose-code:text-blue-300 prose-code:bg-gray-900 prose-code:px-1 prose-code:rounded">
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{tool.quickstart_md}</ReactMarkdown>
          </div>
        </div>
      )}

      {/* Iframe */}
      <div className="flex-1 relative">
        {session.access_url && (
          <iframe
            src={session.access_url}
            className="w-full h-full border-0 animate-[fadeIn_0.4s_ease-in]"
            allow="clipboard-read; clipboard-write"
            title={tool?.name ?? "Tool Session"}
          />
        )}
      </div>
    </div>
  );
}
