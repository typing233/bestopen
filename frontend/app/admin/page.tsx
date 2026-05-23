"use client";

import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { getUser, authHeaders } from "@/lib/auth";
import AdminDashboard from "./dashboard";

interface InviteCode {
  id: string;
  code: string;
  note: string | null;
  used_by_id: string | null;
  used_at: string | null;
  created_at: string;
}

interface ToolItem {
  id: string;
  name: string;
  github_url: string;
  status: string;
  failure_reason: string | null;
  usage_count: number;
  built_at: string | null;
  created_at: string;
}

const STATUS_LABEL: Record<string, { text: string; cls: string }> = {
  ready:       { text: "已就绪", cls: "text-green-400" },
  building:    { text: "构建中", cls: "text-yellow-400 animate-pulse" },
  pending:     { text: "等待中", cls: "text-gray-400" },
  failed:      { text: "失败",   cls: "text-red-400" },
  unsupported: { text: "不支持", cls: "text-orange-400" },
};

export default function AdminPage() {
  const router = useRouter();

  const [codes, setCodes] = useState<InviteCode[]>([]);
  const [note, setNote] = useState("");
  const [codeLoading, setCodeLoading] = useState(false);
  const [newCode, setNewCode] = useState<string | null>(null);
  const [codeError, setCodeError] = useState("");

  const [tools, setTools] = useState<ToolItem[]>([]);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [toolError, setToolError] = useState("");

  useEffect(() => {
    const user = getUser();
    if (!user?.is_admin) {
      router.push("/");
      return;
    }
    loadCodes();
    loadTools();
  }, []);

  async function loadCodes() {
    try {
      const res = await fetch("/api/admin/invite-codes", { headers: authHeaders() });
      if (res.ok) setCodes(await res.json());
    } catch {}
  }

  async function loadTools() {
    try {
      const res = await fetch("/api/admin/tools", { headers: authHeaders() });
      if (res.ok) setTools(await res.json());
    } catch {}
  }

  async function generateCode() {
    setCodeLoading(true);
    setCodeError("");
    setNewCode(null);
    try {
      const res = await fetch("/api/admin/invite-codes", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ note: note.trim() || null }),
      });
      if (!res.ok) {
        const d = await res.json();
        throw new Error(d.detail || "生成失败");
      }
      const code: InviteCode = await res.json();
      setNewCode(code.code);
      setNote("");
      setCodes((prev) => [code, ...prev]);
    } catch (err: any) {
      setCodeError(err.message);
    } finally {
      setCodeLoading(false);
    }
  }

  async function handleDeleteTool(tool: ToolItem) {
    if (!confirm(`确定要删除「${tool.name}」吗？\n\n这将同时删除该工具的 Docker 镜像、所有会话记录和构建记录。下次提交同一仓库地址将重新构建。`)) return;
    setToolError("");
    setDeletingId(tool.id);
    try {
      const res = await fetch(`/api/admin/tools/${tool.id}`, {
        method: "DELETE",
        headers: authHeaders(),
      });
      if (!res.ok) {
        const d = await res.json();
        throw new Error(d.detail || "删除失败");
      }
      setTools((prev) => prev.filter((t) => t.id !== tool.id));
    } catch (err: any) {
      setToolError(err.message);
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <div className="max-w-6xl mx-auto px-4 py-10 space-y-12">

      {/* ── System monitoring dashboard ── */}
      <AdminDashboard />

      <div className="max-w-3xl mx-auto space-y-12">

      {/* ── Tool marketplace management ── */}
      <section>
        <h1 className="text-2xl font-bold mb-6">管理员面板 — 工具市场</h1>
        {toolError && (
          <p className="mb-4 text-red-400 text-sm bg-red-900/20 border border-red-800 rounded-lg px-4 py-2">
            {toolError}
          </p>
        )}
        <div className="space-y-3">
          {tools.map((t) => {
            const s = STATUS_LABEL[t.status] ?? { text: t.status, cls: "text-gray-400" };
            const isDeleting = deletingId === t.id;
            return (
              <div
                key={t.id}
                className="flex items-center justify-between bg-gray-800 border border-gray-700 rounded-xl px-5 py-4"
              >
                <div className="flex-1 min-w-0 mr-4">
                  <p className="font-medium truncate">{t.name}</p>
                  <a
                    href={t.github_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-xs text-blue-400 hover:text-blue-300 truncate block"
                  >
                    {t.github_url}
                  </a>
                  {t.failure_reason && (
                    <p className="text-xs text-red-400 mt-0.5 truncate" title={t.failure_reason}>
                      {t.failure_reason}
                    </p>
                  )}
                </div>
                <div className="flex items-center gap-4 shrink-0">
                  <div className="text-right">
                    <p className={`text-sm font-medium ${s.cls}`}>{s.text}</p>
                    <p className="text-xs text-gray-500">
                      {t.built_at
                        ? new Date(t.built_at).toLocaleDateString("zh-CN")
                        : new Date(t.created_at).toLocaleDateString("zh-CN")}
                    </p>
                  </div>
                  <button
                    onClick={() => handleDeleteTool(t)}
                    disabled={isDeleting || t.status === "building"}
                    title={t.status === "building" ? "构建中，无法删除" : "删除此工具"}
                    className="text-xs bg-red-900/60 hover:bg-red-800 disabled:opacity-40 disabled:cursor-not-allowed text-red-300 px-3 py-1.5 rounded-lg transition-colors"
                  >
                    {isDeleting ? "删除中..." : "删除"}
                  </button>
                </div>
              </div>
            );
          })}
          {tools.length === 0 && (
            <p className="text-gray-500 text-sm text-center py-8">工具市场暂无工具</p>
          )}
        </div>
      </section>

      {/* ── Invite codes ── */}
      <section>
        <h2 className="text-xl font-bold mb-6">邀请码管理</h2>

        <div className="bg-gray-800 border border-gray-700 rounded-xl p-6 mb-6">
          <h3 className="font-semibold mb-4">生成新邀请码</h3>
          <div className="flex gap-3">
            <input
              type="text"
              placeholder="备注（可选，如：张三）"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              className="flex-1 bg-gray-900 border border-gray-700 rounded-lg px-4 py-2 text-white placeholder-gray-500 focus:outline-none focus:border-blue-500"
            />
            <button
              onClick={generateCode}
              disabled={codeLoading}
              className="bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white px-5 py-2 rounded-lg font-medium transition-colors"
            >
              {codeLoading ? "生成中..." : "生成"}
            </button>
          </div>
          {newCode && (
            <div className="mt-4 p-4 bg-green-900/30 border border-green-700 rounded-lg">
              <p className="text-sm text-green-400 mb-1">新邀请码已生成，请复制给用户：</p>
              <p className="font-mono text-xl font-bold text-green-300 tracking-widest">{newCode}</p>
            </div>
          )}
          {codeError && <p className="mt-2 text-red-400 text-sm">{codeError}</p>}
        </div>

        <div className="space-y-3">
          {codes.map((c) => (
            <div
              key={c.id}
              className={`flex items-center justify-between p-4 rounded-lg border ${
                c.used_by_id
                  ? "bg-gray-900 border-gray-700 opacity-60"
                  : "bg-gray-800 border-gray-600"
              }`}
            >
              <div>
                <p className="font-mono font-bold tracking-widest">{c.code}</p>
                {c.note && <p className="text-xs text-gray-400 mt-0.5">{c.note}</p>}
              </div>
              <div className="text-right text-sm">
                {c.used_by_id ? (
                  <span className="text-gray-500">已使用</span>
                ) : (
                  <span className="text-green-400">可用</span>
                )}
                <p className="text-xs text-gray-500 mt-0.5">
                  {new Date(c.created_at).toLocaleDateString("zh-CN")}
                </p>
              </div>
            </div>
          ))}
          {codes.length === 0 && (
            <p className="text-gray-500 text-sm text-center py-8">暂无邀请码</p>
          )}
        </div>
      </section>

      </div>{/* end max-w-3xl wrapper */}

    </div>
  );
}
