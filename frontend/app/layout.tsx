"use client";

import { useState, useEffect } from "react";
import type { Metadata } from "next";
import "./globals.css";
import { getUser, clearAuth, authHeaders, type User } from "@/lib/auth";
import { useRouter, usePathname } from "next/navigation";

function NavBar() {
  const [user, setUser] = useState<User | null>(null);
  const [mounted, setMounted] = useState(false);
  const [activeBuilds, setActiveBuilds] = useState(0);
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    setMounted(true);
    const u = getUser();
    setUser(u);
    if (u) checkActiveBuilds();
  }, [pathname]);

  // Poll for active builds while nav is visible and user is logged in
  useEffect(() => {
    if (!user) return;
    const id = setInterval(checkActiveBuilds, 15_000);
    return () => clearInterval(id);
  }, [user]);

  async function checkActiveBuilds() {
    try {
      const res = await fetch("/api/tools/my-builds?limit=50", { headers: authHeaders() });
      if (!res.ok) return;
      if (!res.headers.get("content-type")?.includes("application/json")) return;
      const items: { job_status: string }[] = await res.json();
      setActiveBuilds(items.filter((i) => i.job_status === "pending" || i.job_status === "running").length);
    } catch {}
  }

  function logout() {
    clearAuth();
    setUser(null);
    setActiveBuilds(0);
    router.push("/login");
  }

  return (
    <nav className="border-b border-gray-800 px-6 py-4 flex items-center justify-between">
      <div className="flex items-center gap-6">
        <a href="/" className="text-lg font-semibold text-white">
          OSS 体验平台
        </a>
        <a href="/tools" className="text-sm text-gray-400 hover:text-white transition-colors">
          工具市场
        </a>
      </div>
      <div className="flex items-center gap-4">
        {mounted && (
          user ? (
            <>
              {user.is_admin && (
                <a href="/admin" className="text-xs text-yellow-400 hover:text-yellow-300 transition-colors">
                  管理员
                </a>
              )}
              {/* My builds link with active indicator */}
              <a
                href="/my-builds"
                className="relative text-sm text-gray-400 hover:text-white transition-colors"
              >
                我的构建
                {activeBuilds > 0 && (
                  <span className="absolute -top-1 -right-3 flex h-2 w-2">
                    <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-blue-400 opacity-75" />
                    <span className="relative inline-flex rounded-full h-2 w-2 bg-blue-500" />
                  </span>
                )}
              </a>
              <span className="text-sm text-gray-500">{user.username}</span>
              <button
                onClick={logout}
                className="text-sm text-gray-400 hover:text-white transition-colors"
              >
                退出
              </button>
            </>
          ) : (
            <>
              <a href="/login" className="text-sm text-gray-400 hover:text-white transition-colors">
                登录
              </a>
              <a
                href="/register"
                className="text-sm bg-blue-600 hover:bg-blue-700 text-white px-4 py-1.5 rounded-lg transition-colors"
              >
                注册
              </a>
            </>
          )
        )}
      </div>
    </nav>
  );
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh">
      <body className="min-h-screen bg-gray-950 text-gray-100">
        <NavBar />
        <main>{children}</main>
      </body>
    </html>
  );
}
