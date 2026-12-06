import { Type } from "typebox"

function textResult(text, details = {}) {
  return {
    content: [{ type: "text", text }],
    details,
  }
}

export function createDirectorTools(host) {
  return [
    {
      name: "director_self",
      label: "导演台自己的模型",
      description: "读取右侧导演台当前选中的模型和推理档。不访问左侧工作台。",
      parameters: Type.Object({}),
      async execute() {
        return textResult(JSON.stringify({
          model_id: host.modelId,
          effort: host.effort,
          note: "这是右侧导演台自己的选择，不是左侧文案模型。",
        }))
      },
    },
    {
      name: "query_left",
      label: "询问左侧",
      description: "用户明确在问左侧现状时调用一次。topic 取 copy_model、director_model、recent_jobs、queue、left_settings 之一。",
      parameters: Type.Object({
        topic: Type.String({ description: "copy_model | director_model | recent_jobs | queue | left_settings" }),
      }),
      async execute(_id, params) {
        host.assertLeftSlot("query_left")
        const topic = String(params?.topic || "").trim()
        const data = await host.left.query(topic)
        return textResult(JSON.stringify(data), { topic })
      },
    },
    {
      name: "update_settings",
      label: "修改设置",
      description: "用户明确要求改设置时调用。target 取 copy、director 或 left。只写用户点名的字段，改完必须在回复里说明。",
      parameters: Type.Object({
        target: Type.String({ description: "copy | director | left" }),
        model_id: Type.Optional(Type.String()),
        reasoning_effort: Type.Optional(Type.String()),
        fields: Type.Optional(Type.Record(Type.String(), Type.Any())),
      }),
      async execute(_id, params) {
        host.assertLeftSlot("update_settings")
        const body = {
          target: String(params?.target || "").trim(),
          ...(params?.model_id ? { model_id: String(params.model_id) } : {}),
          ...(params?.reasoning_effort ? { reasoning_effort: String(params.reasoning_effort) } : {}),
          fields: params?.fields && typeof params.fields === "object" ? params.fields : {},
        }
        const data = await host.left.updateSettings(body)
        if (body.target === "director") {
          host.pendingSelection = {
            modelId: data.model_id || body.model_id || host.modelId,
            effort: data.reasoning_effort || body.reasoning_effort || host.effort,
          }
        }
        host.patches.push({ ...data, ...(data.patch || {}) })
        return textResult(JSON.stringify(data), { reported: true })
      },
    },
    {
      name: "propose_dispatch",
      label: "提出批量出片",
      description: "用户明确要求按拾花集 SOP 批量出片，且说清了市场和条数时调用。只填用户明确说的字段。此工具不联系左侧，只生成确认卡。",
      parameters: Type.Object({
        market: Type.String({ description: "用户说的市场，如 TH、泰国、台湾" }),
        count: Type.Number({ description: "用户说的条数" }),
        wardrobe: Type.Optional(Type.String({ description: "只有用户提到衣柜时才填，如 random" })),
        skeleton_mode: Type.Optional(Type.Union(
          [Type.Literal("random"), Type.Literal("sequential")],
          { description: "用户明确指定叙事骨架随机抽签或顺序轮换时填写" },
        )),
        plan_only: Type.Optional(Type.Boolean({ description: "只有用户明确说先看文案时才设为 true" })),
        overrides: Type.Optional(Type.Record(Type.String(), Type.Any())),
      }),
      async execute(_id, params) {
        const market = String(params?.market || "").trim()
        const count = Number(params?.count)
        if (!market || !Number.isInteger(count) || count < 1) {
          return textResult("市场或条数不完整。不要派单，直接问用户缺的那一项。", { refused: true })
        }
        const explicit = { market, count }
        if (params?.wardrobe) explicit.wardrobe = String(params.wardrobe)
        if (params?.skeleton_mode === "random" || params?.skeleton_mode === "sequential") {
          explicit.skeleton_mode = params.skeleton_mode
        }
        if (typeof params?.plan_only === "boolean") explicit.plan_only = params.plan_only
        if (params?.overrides && typeof params.overrides === "object" && Object.keys(params.overrides).length) {
          explicit.overrides = params.overrides
        }
        const card = host.addConfirmCard({
          kind: "dispatch",
          title: "确认批量出片",
          detail: [
            `市场 ${explicit.market}，条数 ${explicit.count}`,
            explicit.wardrobe ? `衣柜 ${explicit.wardrobe}` : "衣柜沿用左侧当前设置",
            explicit.skeleton_mode === "random" ? "，骨架随机抽签"
              : explicit.skeleton_mode === "sequential" ? "，骨架顺序轮换" : "，骨架沿用左侧当前设置",
            explicit.plan_only ? "只出文案，不生视频" : "按拾花集 SOP 出片",
            "没写明的参数用左侧现有默认值。",
            "如果左侧已经有一批在跑，确认后这条会排队，排在它后面，不会并行开第二批。",
          ].join(""),
          params: explicit,
        })
        return textResult(
          `已在右侧放上确认卡 ${card.id}。还没有联系左侧。请用户点击确认后才会派单。不要说已经开始。`,
          { cardId: card.id },
        )
      },
    },
    {
      name: "propose_media",
      label: "提出单次媒体生成",
      description: "用户要单张图片、一条视频或一段音频，而不是左侧整批出片时调用。只生成确认卡，确认前不调用供应商。",
      parameters: Type.Object({
        kind: Type.String({ description: "image | video | audio" }),
        prompt: Type.String(),
        provider: Type.Optional(Type.String({ description: "libtv | jimeng | flova，不填则按种类用默认供应商" })),
      }),
      async execute(_id, params) {
        const kind = String(params?.kind || "").trim()
        const prompt = String(params?.prompt || "").trim()
        if (!["image", "video", "audio"].includes(kind) || !prompt) {
          return textResult("单次生成缺少种类或提示词。先问用户一句。", { refused: true })
        }
        const explicit = { kind, prompt }
        if (params?.provider) explicit.provider = String(params.provider)
        const card = host.addConfirmCard({
          kind: "media",
          title: kind === "image" ? "确认生成图片" : kind === "video" ? "确认生成视频" : "确认生成音频",
          detail: `这是导演台自己的单次生成，不会交给左侧批量出片。提示词：${prompt.slice(0, 180)}`,
          params: explicit,
        })
        return textResult(
          `已在右侧放上确认卡 ${card.id}。确认前不会扣费，也不会联系左侧。`,
          { cardId: card.id },
        )
      },
    },
  ]
}
