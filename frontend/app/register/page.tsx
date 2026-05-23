"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

export default function RegisterPage() {
  const router = useRouter();
  const [form, setForm] = useState({
    username: "",
    email: "",
    password: "",
    invite_code: "",
  });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  function set(field: string) {
    return (e: React.ChangeEvent<HTMLInputElement>) =>
      setForm((f) => ({ ...f, [field]: e.target.value }));
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError("");
    try {
      const res = await fetch("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...form, invite_code: form.invite_code.toUpperCase() }),
      });
      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.detail || "注册失败");
      }
      router.push("/login?registered=1");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex items-center justify-center min-h-[80vh] px-4">
      <div className="w-full max-w-sm">
        <h1 className="text-2xl font-bold mb-2 text-center">注册账号</h1>
        <p className="text-gray-400 text-sm text-center mb-8">注册需要邀请码</p>
        <form onSubmit={handleSubmit} className="space-y-4">
          {[
            { label: "用户名", field: "username", type: "text", placeholder: "yourname" },
            { label: "邮箱", field: "email", type: "email", placeholder: "you@example.com" },
            { label: "密码", field: "password", type: "password", placeholder: "••••••••" },
            { label: "邀请码", field: "invite_code", type: "text", placeholder: "ABCD-EFGH-1234" },
          ].map(({ label, field, type, placeholder }) => (
            <div key={field}>
              <label className="block text-sm text-gray-400 mb-1">{label}</label>
              <input
                type={type}
                value={(form as any)[field]}
                onChange={set(field)}
                required
                placeholder={placeholder}
                className="w-full bg-gray-800 border border-gray-700 rounded-lg px-4 py-3 text-white placeholder-gray-500 focus:outline-none focus:border-blue-500 uppercase-invite"
                style={field === "invite_code" ? { textTransform: "uppercase" } : {}}
              />
            </div>
          ))}
          {error && <p className="text-red-400 text-sm">{error}</p>}
          <button
            type="submit"
            disabled={loading}
            className="w-full bg-blue-600 hover:bg-blue-700 disabled:opacity-50 text-white py-3 rounded-lg font-medium transition-colors"
          >
            {loading ? "注册中..." : "注册"}
          </button>
        </form>
        <p className="mt-6 text-center text-sm text-gray-400">
          已有账号？{" "}
          <a href="/login" className="text-blue-400 hover:underline">
            直接登录
          </a>
        </p>
      </div>
    </div>
  );
}
