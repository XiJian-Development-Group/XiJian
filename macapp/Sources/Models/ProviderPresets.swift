import Foundation

/// 远程 AI 的预置提供商。
///
/// 全部按「OpenAI 兼容」的 base URL 填写：这类端点的用法一致——把密钥放在
/// Authorization: Bearer 里，向 `<baseURL>/chat/completions` 发请求。端点本身
/// 可以随时改，所以这里给的是模板不是硬编码限制。
struct ProviderPreset: Identifiable, Hashable {
    let id: String
    let name: String
    let baseURL: String
    /// 取值提示：模型 ID 大致长什么样
    let modelHint: String
    /// 备注（地区、特殊要求）
    let note: String?
}

enum ProviderPresets {

    static let customID = "custom"

    static let all: [ProviderPreset] = [
        // 国际
        .init(id: "openai", name: "OpenAI",
              baseURL: "https://api.openai.com/v1",
              modelHint: "gpt-4o-mini / gpt-4.1", note: nil),
        .init(id: "openrouter", name: "OpenRouter",
              baseURL: "https://openrouter.ai/api/v1",
              modelHint: "openai/gpt-4o-mini", note: "聚合多家模型，一个密钥可用"),
        .init(id: "opencode-zen", name: "OpenCode Zen（按量付费）",
              baseURL: "https://opencode.ai/inference/openai/v1",
              modelHint: "deepseek-v4.1-flash / glm-5.3",
              note: "Console 的按量付费网关，密钥以 oc_sk_ 开头"),
        .init(id: "opencode-go", name: "OpenCode Go（订阅）",
              baseURL: "https://opencode.ai/inference/go/openai/v1",
              modelHint: "deepseek-v4.1-flash / kimi-k2.5",
              note: "Go / Go Plus 订阅专用端点，需要工作区的 Go 订阅"),
        .init(id: "anthropic-proxy", name: "Anthropic (OpenAI 兼容网关)",
              baseURL: "https://api.anthropic.com/v1",
              modelHint: "claude-sonnet-4", note: "需要网关做格式转换"),
        .init(id: "google-gemini", name: "Google Gemini",
              baseURL: "https://generativelanguage.googleapis.com/v1beta/openai",
              modelHint: "gemini-2.0-flash", note: "官方 OpenAI 兼容层"),
        .init(id: "xai", name: "xAI Grok",
              baseURL: "https://api.x.ai/v1",
              modelHint: "grok-2-latest", note: nil),
        .init(id: "mistral", name: "Mistral",
              baseURL: "https://api.mistral.ai/v1",
              modelHint: "mistral-large-latest", note: nil),
        .init(id: "cohere", name: "Cohere",
              baseURL: "https://api.cohere.ai/compatibility/v1",
              modelHint: "command-r-plus", note: "兼容层"),
        .init(id: "perplexity", name: "Perplexity",
              baseURL: "https://api.perplexity.ai",
              modelHint: "sonar-pro", note: "内置联网搜索"),
        .init(id: "groq", name: "Groq",
              baseURL: "https://api.groq.com/openai/v1",
              modelHint: "llama-3.3-70b-versatile", note: "推理速度很快"),
        .init(id: "together", name: "Together AI",
              baseURL: "https://api.together.xyz/v1",
              modelHint: "meta-llama/Llama-3.3-70B-Instruct-Turbo", note: nil),
        .init(id: "fireworks", name: "Fireworks AI",
              baseURL: "https://api.fireworks.ai/inference/v1",
              modelHint: "accounts/fireworks/models/llama-v3p1-70b-instruct", note: nil),
        .init(id: "deepinfra", name: "DeepInfra",
              baseURL: "https://api.deepinfra.com/v1/openai",
              modelHint: "meta-llama/Meta-Llama-3.1-70B-Instruct", note: nil),
        .init(id: "anyscale", name: "Anyscale Endpoints",
              baseURL: "https://api.endpoints.anyscale.com/v1",
              modelHint: "meta-llama/Meta-Llama-3.1-70B-Instruct", note: nil),
        .init(id: "novita", name: "Novita AI",
              baseURL: "https://api.novita.ai/v3/openai",
              modelHint: "meta-llama/llama-3.1-70b-instruct", note: nil),
        .init(id: "hyperbolic", name: "Hyperbolic",
              baseURL: "https://api.hyperbolic.xyz/v1",
              modelHint: "meta-llama/Meta-Llama-3.1-70B-Instruct", note: nil),
        .init(id: "lambda", name: "Lambda Labs",
              baseURL: "https://api.lambdalabs.com/v1",
              modelHint: "llama3.1-70b-instruct", note: nil),
        .init(id: "nebius", name: "Nebius AI Studio",
              baseURL: "https://api.studio.nebius.ai/v1",
              modelHint: "meta-llama/Llama-3.3-70B-Instruct", note: nil),
        .init(id: "sambanova", name: "SambaNova",
              baseURL: "https://api.sambanova.ai/v1",
              modelHint: "Meta-Llama-3.3-70B-Instruct", note: nil),
        .init(id: "cerebras", name: "Cerebras",
              baseURL: "https://api.cerebras.ai/v1",
              modelHint: "llama-3.3-70b", note: nil),
        .init(id: "lepton", name: "Lepton AI",
              baseURL: "https://api.lepton.ai/api/v1",
              modelHint: "llama3-70b", note: nil),
        .init(id: "nvidia", name: "NVIDIA NIM",
              baseURL: "https://integrate.api.nvidia.com/v1",
              modelHint: "meta/llama-3.1-70b-instruct", note: nil),
        .init(id: "upstage", name: "Upstage Solar",
              baseURL: "https://api.upstage.ai/v1/solar",
              modelHint: "solar-pro", note: nil),
        .init(id: "reka", name: "Reka",
              baseURL: "https://api.reka.ai/v1",
              modelHint: "reka-core", note: nil),
        .init(id: "ai21", name: "AI21 Labs",
              baseURL: "https://api.ai21.com/studio/v1",
              modelHint: "jamba-1.5-large", note: nil),
        .init(id: "github-models", name: "GitHub Models",
              baseURL: "https://models.inference.ai.azure.com",
              modelHint: "gpt-4o-mini", note: "用 GitHub Token 当密钥"),
        .init(id: "huggingface", name: "Hugging Face Inference",
              baseURL: "https://api-inference.huggingface.co/v1",
              modelHint: "meta-llama/Llama-3.1-8B-Instruct", note: nil),
        .init(id: "cloudflare", name: "Cloudflare Workers AI",
              baseURL: "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1",
              modelHint: "@cf/meta/llama-3.1-8b-instruct",
              note: "要把 {account_id} 换成自己的账号 ID"),
        .init(id: "azure-openai", name: "Azure OpenAI",
              baseURL: "https://{resource}.openai.azure.com/openai/deployments/{deployment}/",
              modelHint: "部署名",
              note: "要填资源名与部署名，密钥走 api-key 头（可能需要网关转换）"),
        .init(id: "modelscope", name: "ModelScope 魔搭",
              baseURL: "https://api-inference.modelscope.cn/v1",
              modelHint: "Qwen/Qwen2.5-72B-Instruct", note: nil),

        // 国内
        .init(id: "deepseek", name: "DeepSeek",
              baseURL: "https://api.deepseek.com/v1",
              modelHint: "deepseek-chat", note: nil),
        .init(id: "moonshot", name: "Moonshot 月之暗面",
              baseURL: "https://api.moonshot.cn/v1",
              modelHint: "moonshot-v1-8k", note: nil),
        .init(id: "moonshot-intl", name: "Moonshot (国际站)",
              baseURL: "https://api.moonshot.ai/v1",
              modelHint: "moonshot-v1-8k", note: nil),
        .init(id: "zhipu", name: "智谱 GLM",
              baseURL: "https://open.bigmodel.cn/api/paas/v4",
              modelHint: "glm-4-plus", note: nil),
        .init(id: "dashscope", name: "阿里云百炼 / 通义千问",
              baseURL: "https://dashscope.aliyuncs.com/compatible-mode/v1",
              modelHint: "qwen-plus", note: nil),
        .init(id: "dashscope-intl", name: "阿里云百炼 (国际站)",
              baseURL: "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
              modelHint: "qwen-plus", note: nil),
        .init(id: "volcengine", name: "火山引擎 方舟",
              baseURL: "https://ark.cn-beijing.volces.com/api/v3",
              modelHint: "doubao-pro-32k", note: "模型 ID 是推理接入点 ID"),
        .init(id: "siliconflow", name: "硅基流动 SiliconFlow",
              baseURL: "https://api.siliconflow.cn/v1",
              modelHint: "Qwen/Qwen2.5-72B-Instruct", note: nil),
        .init(id: "minimax", name: "MiniMax",
              baseURL: "https://api.minimax.chat/v1",
              modelHint: "abab6.5s-chat", note: nil),
        .init(id: "minimax-intl", name: "MiniMax (国际站)",
              baseURL: "https://api.minimaxi.com/v1",
              modelHint: "abab6.5s-chat", note: nil),
        .init(id: "baichuan", name: "百川智能",
              baseURL: "https://api.baichuan-ai.com/v1",
              modelHint: "Baichuan4", note: nil),
        .init(id: "stepfun", name: "阶跃星辰 StepFun",
              baseURL: "https://api.stepfun.com/v1",
              modelHint: "step-2-16k", note: nil),
        .init(id: "yi", name: "零一万物 Yi",
              baseURL: "https://api.lingyiwanwu.com/v1",
              modelHint: "yi-large", note: nil),
        .init(id: "spark", name: "讯飞星火",
              baseURL: "https://spark-api-open.xf-yun.com/v1",
              modelHint: "generalv3.5", note: nil),
        .init(id: "hunyuan", name: "腾讯混元",
              baseURL: "https://api.hunyuan.cloud.tencent.com/v1",
              modelHint: "hunyuan-turbos-latest", note: nil),
        .init(id: "qianfan", name: "百度千帆",
              baseURL: "https://qianfan.baidubce.com/v2",
              modelHint: "ernie-4.0-8k", note: nil),
        .init(id: "aihubmix", name: "AiHubMix",
              baseURL: "https://aihubmix.com/v1",
              modelHint: "gpt-4o-mini", note: "聚合站"),
        .init(id: "ohmygpt", name: "OhMyGPT",
              baseURL: "https://api.ohmygpt.com/v1",
              modelHint: "gpt-4o-mini", note: "聚合站"),
        .init(id: "api2d", name: "API2D",
              baseURL: "https://openai.api2d.net/v1",
              modelHint: "gpt-3.5-turbo", note: "聚合站"),

        // 本地服务
        .init(id: "ollama", name: "Ollama（本机）",
              baseURL: "http://127.0.0.1:11434/v1",
              modelHint: "qwen2.5:7b", note: "先在本机跑 ollama serve"),
        .init(id: "lmstudio", name: "LM Studio（本机）",
              baseURL: "http://127.0.0.1:1234/v1",
              modelHint: "本地模型标识", note: "打开 Local Server"),
        .init(id: "vllm", name: "vLLM（自建）",
              baseURL: "http://127.0.0.1:8000/v1",
              modelHint: "模型路径或名字", note: nil),
        .init(id: "llamacpp", name: "llama.cpp server",
              baseURL: "http://127.0.0.1:8080/v1",
              modelHint: "本地模型名", note: nil),
        .init(id: "localai", name: "LocalAI",
              baseURL: "http://127.0.0.1:8080/v1",
              modelHint: "模型名", note: nil),
        .init(id: "textgen", name: "text-generation-webui",
              baseURL: "http://127.0.0.1:5000/v1",
              modelHint: "模型名", note: "开启 API 扩展"),
        .init(id: "jan", name: "Jan",
              baseURL: "http://127.0.0.1:1337/v1",
              modelHint: "模型名", note: nil),
        .init(id: "oneapi", name: "One API / New API（自建聚合）",
              baseURL: "http://127.0.0.1:3000/v1",
              modelHint: "按渠道配置", note: nil),
    ]

    /// OpenCode Go 要求每个请求带稳定的会话 ID（`x-opencode-session`），
    /// 否则会被判成不合格客户端。按 baseURL 自动补上，用户不用手填。
    static func requiredHeaders(forBaseURL url: String) -> [String: String] {
        guard let host = URL(string: url)?.host, host.contains("opencode.ai") else { return [:] }
        return ["x-opencode-session": "xijian-" + stableSessionID()]
    }

    /// 进程内稳定即可：同一个后端反复请求复用同一个会话，避免缓存失效。
    private static let sessionID = UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    private static func stableSessionID() -> String { sessionID }

    static func preset(for id: String) -> ProviderPreset? {
        all.first { $0.id == id }
    }

    /// 端点反查预置（用于「当前端点属于哪家」的显示）
    static func preset(forBaseURL url: String) -> ProviderPreset? {
        let normalized = url.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        return all.first {
            $0.baseURL.trimmingCharacters(in: CharacterSet(charactersIn: "/")) == normalized
        }
    }
}
