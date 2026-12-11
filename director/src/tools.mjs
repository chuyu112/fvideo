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
      description: "仅在用户明确要求实际生成单张图片、一条视频或一段配音时调用。提示词、录音指导、剧本、分镜、摄影方案等直接用文字答复。此工具只接收文字，先生成确认卡。",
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
    {
      name: "propose_job_edit",
      label: "提交工作区任务修改建议卡",
      description:
        "审核工作区任务并给出具体改写版本时调用，生成一键应用修改的确认卡（不会直接改动工作区，用户可点确认直接写回，或自己手动修改）。参数：run_id、job_id（均必填），以及要改的字段 title / copywriting / video_prompt / duration（至少一项）和简短 summary。",
      parameters: Type.Object({
        run_id: Type.String({ description: "工作区任务所属批次 run_id" }),
        job_id: Type.String({ description: "工作区任务 job_id" }),
        title: Type.Optional(Type.String({ description: "建议修改后的新标题" })),
        copywriting: Type.Optional(Type.String({ description: "建议修改后的新口播文案" })),
        video_prompt: Type.Optional(Type.String({ description: "建议修改后的新视频提示词" })),
        duration: Type.Optional(Type.Number({ description: "建议修改后的秒数（可选）" })),
        summary: Type.Optional(Type.String({ description: "一句话说明改了什么" })),
      }),
      async execute(_id, params) {
        const runId = String(params?.run_id || "").trim()
        const jobId = String(params?.job_id || "").trim()
        if (!runId || !jobId) {
          return textResult("缺少 run_id 或 job_id，无法生成修改确认卡。", { refused: true })
        }
        const patch = {}
        if (typeof params?.title === "string" && params.title.trim()) patch.title = params.title.trim()
        if (typeof params?.copywriting === "string" && params.copywriting.trim()) patch.copywriting = params.copywriting.trim()
        if (typeof params?.video_prompt === "string" && params.video_prompt.trim()) patch.video_prompt = params.video_prompt.trim()
        if (typeof params?.duration === "number" && Number.isFinite(params.duration)) patch.duration = Math.round(params.duration)
        if (!Object.keys(patch).length) {
          return textResult("没有可写入的修改字段（title / copywriting / video_prompt / duration 至少填一项）。", { refused: true })
        }
        const labels = []
        if (patch.title) labels.push(`标题：${patch.title}`)
        if (patch.copywriting) labels.push(`文案：${patch.copywriting.slice(0, 120)}${patch.copywriting.length > 120 ? "…" : ""}`)
        if (patch.video_prompt) labels.push(`提示词（${patch.video_prompt.length} 字）`)
        if (patch.duration) labels.push(`时长：${patch.duration}s`)
        const summary = String(params?.summary || "").trim()
        const detail = [summary, ...labels].filter(Boolean).join("\n")
        const card = host.addConfirmCard({
          kind: "job_edit",
          title: "一键写入导演修改到工作区",
          detail,
          params: { run_id: runId, job_id: jobId, patch },
        })
        return textResult(
          `已生成修改确认卡 ${card.id}。用户点击确认后就会把修改直接写回工作区任务 ${jobId}；用户也可以照你的建议手动修改。`,
          { cardId: card.id },
        )
      },
    },
    {
      name: "edit_job",
      label: "直接修改工作区任务",
      description:
        "当用户明确要求导演台直接修改工作区某条任务的标题、文案或提示词时调用，直接写回左侧工作区。参数：run_id、job_id（均必填），以及要修改的 title / copywriting / video_prompt / duration（至少一项）。",
      parameters: Type.Object({
        run_id: Type.String({ description: "工作区任务所属批次 run_id" }),
        job_id: Type.String({ description: "工作区任务 job_id" }),
        title: Type.Optional(Type.String({ description: "新的任务标题" })),
        copywriting: Type.Optional(Type.String({ description: "新的口播文案" })),
        video_prompt: Type.Optional(Type.String({ description: "新的视频提示词" })),
        duration: Type.Optional(Type.Number({ description: "新的秒数（可选）" })),
      }),
      async execute(_id, params) {
        const runId = String(params?.run_id || "").trim()
        const jobId = String(params?.job_id || "").trim()
        if (!runId || !jobId) {
          return textResult("缺少 run_id 或 job_id，无法修改任务。", { refused: true })
        }
        const patch = {}
        if (typeof params?.title === "string") patch.title = params.title.trim()
        if (typeof params?.copywriting === "string") patch.copywriting = params.copywriting.trim()
        if (typeof params?.video_prompt === "string") patch.video_prompt = params.video_prompt.trim()
        if (typeof params?.duration === "number" && Number.isFinite(params.duration)) patch.duration = Math.round(params.duration)
        if (!Object.keys(patch).length) {
          return textResult("至少需要提供 title、copywriting、video_prompt 或 duration 之一。", { refused: true })
        }
        host.assertLeftSlot("edit_job")
        const data = await host.left.editJob(runId, jobId, patch)
        const changed = Array.isArray(data.changed) && data.changed.length ? data.changed.join("、") : "内容"
        host.patches.push({
          target: "job",
          run_id: runId,
          job_id: jobId,
          batch: data.batch || null,
          report: `导演台已直接更新工作区任务的${changed}`,
        })
        return textResult(
          JSON.stringify({ ok: true, run_id: runId, job_id: jobId, changed: data.changed || Object.keys(patch) }),
          { edited: true },
        )
      },
    },
  ]
}
