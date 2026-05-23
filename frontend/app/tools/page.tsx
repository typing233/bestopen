import Link from "next/link";

interface Tool {
  id: string;
  name: string;
  description: string | null;
  project_type: string | null;
  status: string;
  usage_count: number;
  category: string | null;
  star_count: number | null;
}

const TYPE_LABELS: Record<string, string> = {
  web_ui: "Web UI",
  cli: "CLI",
  python_lib: "Gradio",
  desktop: "桌面",
};

const CATEGORY_COLORS: Record<string, string> = {
  "AI工具": "bg-purple-900/50 text-purple-300 border-purple-700/50",
  "文档处理": "bg-blue-900/50 text-blue-300 border-blue-700/50",
  "图像视频": "bg-pink-900/50 text-pink-300 border-pink-700/50",
  "代码开发": "bg-green-900/50 text-green-300 border-green-700/50",
  "数据分析": "bg-orange-900/50 text-orange-300 border-orange-700/50",
  "文件管理": "bg-cyan-900/50 text-cyan-300 border-cyan-700/50",
  "其他": "bg-gray-700/50 text-gray-300 border-gray-600/50",
};

async function getTools(category?: string) {
  const apiUrl = process.env.BACKEND_URL || "http://backend:8000";
  const url = new URL(`${apiUrl}/api/tools`);
  if (category) url.searchParams.set("category", category);
  url.searchParams.set("page_size", "50");
  try {
    const res = await fetch(url.toString(), { cache: "no-store" });
    if (!res.ok) return { tools: [] };
    return res.json();
  } catch {
    return { tools: [] };
  }
}

export default async function ToolsPage({
  searchParams,
}: {
  searchParams: Promise<{ category?: string }>;
}) {
  const { category } = await searchParams;
  const data = await getTools(category);
  const tools: Tool[] = data.tools || [];

  const CATEGORIES = ["AI工具", "文档处理", "图像视频", "代码开发", "数据分析", "文件管理", "其他"];

  return (
    <div className="max-w-6xl mx-auto px-4 py-10">
      <h1 className="text-2xl font-bold mb-6">工具市场</h1>

      <div className="flex gap-2 mb-6 flex-wrap">
        <Link
          href="/tools"
          className={`px-3 py-1.5 rounded text-sm transition-colors ${!category ? "bg-blue-600 text-white" : "bg-gray-800 text-gray-300 hover:bg-gray-700"}`}
        >
          全部
        </Link>
        {CATEGORIES.map((cat) => (
          <Link
            key={cat}
            href={`/tools?category=${encodeURIComponent(cat)}`}
            className={`px-3 py-1.5 rounded text-sm transition-colors ${category === cat ? "bg-blue-600 text-white" : "bg-gray-800 text-gray-300 hover:bg-gray-700"}`}
          >
            {cat}
          </Link>
        ))}
      </div>

      {tools.length === 0 ? (
        <div className="text-gray-500 text-center py-20">
          暂无工具。
          <a href="/" className="text-blue-400 ml-2 hover:text-blue-300">提交第一个工具 →</a>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {tools.map((tool) => (
            <Link
              key={tool.id}
              href={`/tools/${tool.id}`}
              className="block bg-gray-800 hover:bg-gray-750 border border-gray-700 hover:border-gray-600 rounded-lg p-4 transition-colors"
            >
              <div className="flex items-start justify-between mb-2">
                <h3 className="font-medium text-white truncate flex-1 mr-2">{tool.name}</h3>
                <div className="flex items-center gap-1.5 shrink-0">
                  {tool.category && (
                    <span className={`text-xs px-2 py-0.5 rounded border ${CATEGORY_COLORS[tool.category] || CATEGORY_COLORS["其他"]}`}>
                      {tool.category}
                    </span>
                  )}
                  {tool.project_type && (
                    <span className="text-xs bg-gray-700 text-gray-300 px-2 py-0.5 rounded">
                      {TYPE_LABELS[tool.project_type] || tool.project_type}
                    </span>
                  )}
                </div>
              </div>
              {tool.description && (
                <p className="text-xs text-gray-400 line-clamp-2 mb-3">{tool.description}</p>
              )}
              <div className="flex items-center justify-between text-xs text-gray-500">
                <span>使用 {tool.usage_count} 次</span>
                {tool.star_count != null && <span>★ {tool.star_count.toLocaleString()}</span>}
                <span className={tool.status === "ready" ? "text-green-400" : "text-yellow-400"}>
                  {tool.status === "ready" ? "● 可用" : `● ${tool.status}`}
                </span>
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
