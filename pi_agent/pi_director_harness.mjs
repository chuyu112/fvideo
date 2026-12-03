#!/usr/bin/env node
/**
 * FVideo Pi Agent Conversation & Context Harness.
 *
 * Built on @earendil-works/pi-agent-core + @earendil-works/pi-ai + @earendil-works/pi-schema.
 * Responsibilities:
 *   - Maintains persistent multi-turn conversation transcript & workspace context
 *   - Executes typed Pi AgentTools to update locked workspace settings, refine region scripts,
 *     inspect ADK batch status, or trigger the Google ADK mass-production pipeline
 *   - Streams NDJSON events to stdout for the native macOS SwiftUI FVideo app
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Agent } from '@earendil-works/pi-agent-core';
import { createAssistantMessageEventStream } from '@earendil-works/pi-ai';
import { arr, bool, int, obj, opt, str } from '@earendil-works/pi-schema';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const PROJECT_ROOT = path.resolve(__dirname, '..');
const WORKSPACE_DIR = path.join(PROJECT_ROOT, 'workspace', 'fvideo_app');
const SESSION_PATH = path.join(WORKSPACE_DIR, 'pi_session.json');
const MANIFEST_PATH = path.join(WORKSPACE_DIR, 'manifest.json');

function emit(event, payload = {}) {
  process.stdout.write(JSON.stringify({ event, ts: new Date().toISOString(), ...payload }) + '\n');
}

function enrichedEnv() {
  const home = os.homedir();
  const extra = `${path.join(home, '.local', 'bin')}:${path.join(home, '.libtv')}:/opt/homebrew/bin:/usr/local/bin`;
  return { ...process.env, PATH: `${extra}:${process.env.PATH || '/usr/bin:/bin'}` };
}

function findBinary(name) {
  const home = os.homedir();
  const candidates = [
    path.join(home, '.local', 'bin', name),
    `/opt/homebrew/bin/${name}`,
    `/usr/local/bin/${name}`,
  ];
  for (const c of candidates) {
    try {
      fs.accessSync(c, fs.constants.X_OK);
      return c;
    } catch {
      // continue
    }
  }
  return null;
}

function findAgyBinary() {
  return findBinary('agy') || 'agy';
}

const DEFAULT_LLM_MODEL = 'gpt-6.2-sol';
const DEFAULT_REASONING_EFFORT = 'xhigh';
const VALID_EFFORTS = new Set(['low', 'medium', 'high', 'xhigh', 'max', 'ultra']);
const AGY_FAMILY_EFFORTS = {
  'gemini-4-neon': ['low', 'medium', 'high', 'xhigh'],
  'gemini-4-hydrogen': ['low', 'medium', 'high', 'xhigh'],
  'gemini-4-carbon': ['low', 'medium', 'high'],
  'claude-opus-5-5': ['low', 'medium', 'high'],
  'claude-sonnet-5-5': ['low', 'medium', 'high'],
};

function isAgyModel(llmModel) {
  const s = String(llmModel || '').trim().toLowerCase();
  return s.startsWith('agy:') || s.startsWith('gemini-') || s.startsWith('claude-');
}

function resolveAgyModel(llmModel, reasoningEffort = DEFAULT_REASONING_EFFORT) {
  let raw = String(llmModel || '').trim();
  if (raw.toLowerCase().startsWith('agy:')) {
    raw = raw.slice(4).trim();
  }
  if (!raw || !isAgyModel(raw)) {
    raw = 'gemini-4-neon';
  }
  const valid = AGY_FAMILY_EFFORTS[raw];
  if (valid) {
    let eff = String(reasoningEffort || 'high').trim().toLowerCase();
    if (!valid.includes(eff)) {
      eff = ['max', 'ultra', 'xhigh'].includes(eff) ? valid[valid.length - 1] : (valid.includes('high') ? 'high' : valid[valid.length - 1]);
    }
    return `${raw}-${eff}`;
  }
  return raw;
}

function findCodexBinary() {
  const preferred = [
    process.env.FVIDEO_CODEX_BIN,
    '/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex',
    '/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex',
  ].filter(Boolean);
  for (const c of preferred) {
    try {
      fs.accessSync(c, fs.constants.X_OK);
      return c;
    } catch {
      // continue
    }
  }
  return findBinary('codex');
}

function loadSession() {
  try {
    if (fs.existsSync(SESSION_PATH)) {
      const parsed = JSON.parse(fs.readFileSync(SESSION_PATH, 'utf8'));
      if (Array.isArray(parsed.uiMessages) && Array.isArray(parsed.piMessages)) {
        return parsed;
      }
    }
  } catch {
    // start fresh on corrupt session
  }
  return { version: 1, uiMessages: [], piMessages: [] };
}

function saveSession(session) {
  fs.mkdirSync(WORKSPACE_DIR, { recursive: true });
  const tmp = `${SESSION_PATH}.tmp.${process.pid}`;
  fs.writeFileSync(tmp, JSON.stringify(session, null, 2), 'utf8');
  fs.renameSync(tmp, SESSION_PATH);
}

function readLatestManifestSummary() {
  try {
    if (!fs.existsSync(MANIFEST_PATH)) return { totalBatches: 0, latestBatch: null };
    const data = JSON.parse(fs.readFileSync(MANIFEST_PATH, 'utf8'));
    const batches = Object.values(data.batches || {}).sort((a, b) =>
      String(b.created_at || '').localeCompare(String(a.created_at || ''))
    );
    const latest = batches[0] || null;
    if (!latest) return { totalBatches: 0, latestBatch: null };
    return {
      totalBatches: batches.length,
      latestBatch: {
        id: latest.id,
        name: latest.name,
        status: latest.status,
        model_name: latest.model_name,
        ratio: latest.ratio,
        duration: latest.duration,
        jobs: (latest.jobs || []).map((j) => ({
          id: j.id,
          region: j.region,
          variant: j.variant,
          title: j.title,
          status: j.status,
          progress: j.progress,
          cached: j.cached,
          copywriting: j.copywriting,
          error: j.error,
        })),
      },
    };
  } catch {
    return { totalBatches: 0, latestBatch: null };
  }
}

const PI_MODEL = {
  id: 'codex-local-primary',
  name: 'Local Codex (GPT-5.6 / agy fallback)',
  api: 'pi-messages',
  provider: 'openai',
  baseUrl: 'local://codex',
  reasoning: false,
  input: ['text'],
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
  contextWindow: 128000,
  maxTokens: 4096,
};

const EMPTY_USAGE = {
  input: 0,
  output: 0,
  cacheRead: 0,
  cacheWrite: 0,
  totalTokens: 0,
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
};

const TURN_JSON_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  required: ['reply', 'tool_calls'],
  properties: {
    reply: {
      type: 'string',
      description: 'Natural, concise Chinese response for the user. Leave empty string when calling tools first.',
    },
    tool_calls: {
      type: 'array',
      items: {
        type: 'object',
        additionalProperties: false,
        required: ['name', 'arguments_json'],
        properties: {
          name: { type: 'string' },
          arguments_json: {
            type: 'string',
            description: 'Valid JSON object string matching the tool parameters schema.',
          },
        },
      },
    },
  },
};

function renderTranscriptForAgy(context) {
  const lines = [];
  for (const msg of context.messages || []) {
    if (msg.role === 'system') {
      const text = typeof msg.content === 'string'
        ? msg.content
        : Array.isArray(msg.content)
          ? msg.content.map((c) => c.text || '').join('\n')
          : JSON.stringify(msg.content);
      lines.push(`[SYSTEM]\n${text}`);
      if (Array.isArray(msg.tools) && msg.tools.length > 0) {
        lines.push('[AVAILABLE_PI_TOOLS]');
        for (const t of msg.tools) {
          lines.push(`- ${t.name}: ${t.description} | schema=${JSON.stringify(t.parameters)}`);
        }
      }
    } else if (msg.role === 'user') {
      const text = typeof msg.content === 'string'
        ? msg.content
        : Array.isArray(msg.content)
          ? msg.content.map((c) => c.text || '').join('\n')
          : JSON.stringify(msg.content);
      lines.push(`[USER]\n${text}`);
    } else if (msg.role === 'assistant') {
      const parts = (msg.content || []).map((block) => {
        if (block.type === 'text') return block.text;
        if (block.type === 'toolCall') return `TOOL_CALL ${block.name}(${JSON.stringify(block.arguments)})`;
        return '';
      });
      lines.push(`[ASSISTANT]\n${parts.filter(Boolean).join('\n')}`);
    } else if (msg.role === 'toolResult') {
      const text = (msg.content || []).map((c) => c.text || '').join('\n');
      lines.push(`[TOOL_RESULT ${msg.toolName} isError=${Boolean(msg.isError)}]\n${text}`);
    }
  }
  lines.push(
    '\n请严格按照 JSON Schema 返回：\n' +
    '- 若需要修改工作台设置、改写某地区文案、查询批次或启动 Google ADK 量产工作流，请在 tool_calls 中填入对应工具名和 JSON 参数字符串（arguments_json），reply 置空 ""；\n' +
    '- 若工具已执行完毕（上面已有最新 TOOL_RESULT）或只需直接回答用户，请将 tool_calls 设为 []，在 reply 中用简洁清晰的中文回复用户。'
  );
  return lines.join('\n\n');
}

function callCodexStructured(promptText, llmModel = DEFAULT_LLM_MODEL, reasoningEffort = DEFAULT_REASONING_EFFORT) {
  return new Promise((resolve, reject) => {
    const codexBin = findCodexBinary();
    if (!codexBin) {
      reject(new Error('未找到本机 codex CLI'));
      return;
    }
    const model = isAgyModel(llmModel)
      ? DEFAULT_LLM_MODEL
      : String(llmModel || DEFAULT_LLM_MODEL);
    const effort = VALID_EFFORTS.has(String(reasoningEffort || '').toLowerCase())
      ? String(reasoningEffort).toLowerCase()
      : DEFAULT_REASONING_EFFORT;

    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'fvideo_pi_codex_'));
    const schemaPath = path.join(tmpDir, 'schema.json');
    const outPath = path.join(tmpDir, 'out.json');
    fs.writeFileSync(schemaPath, JSON.stringify(TURN_JSON_SCHEMA), 'utf8');

    const cleanup = () => {
      try {
        fs.rmSync(tmpDir, { recursive: true, force: true });
      } catch {
        // ignore cleanup error
      }
    };

    const args = [
      '-a',
      'never',
      'exec',
      '--ephemeral',
      '--skip-git-repo-check',
      '--ignore-user-config',
      '-s',
      'read-only',
      '-m',
      model,
      '-c',
      `model_reasoning_effort="${effort}"`,
      '--output-schema',
      schemaPath,
      '-o',
      outPath,
      '-',
    ];
    const child = spawn(codexBin, args, {
      cwd: PROJECT_ROOT,
      env: enrichedEnv(),
      stdio: ['pipe', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      try {
        child.kill('SIGKILL');
      } catch {
        // ignore
      }
    }, 240000);

    child.stdout.on('data', (d) => { stdout += d.toString('utf8'); });
    child.stderr.on('data', (d) => { stderr += d.toString('utf8'); });
    child.on('error', (err) => {
      clearTimeout(timer);
      cleanup();
      reject(err);
    });
    child.on('close', (code) => {
      clearTimeout(timer);
      try {
        if (code !== 0) {
          reject(new Error(`codex(${model}/${effort}) exit ${code}：${(stderr || stdout).slice(-400)}`));
          return;
        }
        const raw = fs.existsSync(outPath) ? fs.readFileSync(outPath, 'utf8').trim() : stdout.trim();
        if (!raw) {
          reject(new Error('codex exec 返回空输出'));
          return;
        }
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== 'object') {
          reject(new Error('codex exec 返回非 JSON 对象'));
          return;
        }
        resolve(parsed);
      } catch (err) {
        reject(new Error(`解析 codex 输出失败：${err.message}`));
      } finally {
        cleanup();
      }
    });
    child.stdin.write(promptText, 'utf8');
    child.stdin.end();
  });
}

function callAgyStructured(promptText, llmModel = 'agy:gemini-4-neon', reasoningEffort = DEFAULT_REASONING_EFFORT) {
  return new Promise((resolve, reject) => {
    const agyBin = findAgyBinary();
    const agyModel = resolveAgyModel(llmModel, reasoningEffort);
    const args = [
      '-p',
      promptText,
      '--model',
      agyModel,
      '--output-format',
      'json',
      '--json-schema',
      JSON.stringify(TURN_JSON_SCHEMA),
      '--print-timeout',
      '240s',
      '--disable-slash-commands',
    ];
    const child = spawn(agyBin, args, {
      cwd: PROJECT_ROOT,
      env: enrichedEnv(),
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', (d) => { stdout += d.toString('utf8'); });
    child.stderr.on('data', (d) => { stderr += d.toString('utf8'); });
    child.on('error', (err) => reject(err));
    child.on('close', (code) => {
      if (code !== 0) {
        reject(new Error(`agy(${agyModel}) 退出码 ${code}：${stderr.slice(-400)}`));
        return;
      }
      try {
        const envelope = JSON.parse(stdout);
        if (Array.isArray(envelope.denied_actions) && envelope.denied_actions.length > 0) {
          reject(new Error(`agy -p 触发受限动作：${JSON.stringify(envelope.denied_actions)}`));
          return;
        }
        if (String(envelope.status || '').toUpperCase() === 'ERROR' || envelope.error) {
          reject(new Error(`agy -p 返回错误：${envelope.error || envelope.status}`));
          return;
        }
        const out = envelope.structured_output;
        if (!out || typeof out !== 'object') {
          reject(new Error('agy -p 未返回有效 structured_output'));
          return;
        }
        resolve(out);
      } catch (err) {
        reject(new Error(`解析 agy 输出失败：${err.message}`));
      }
    });
  });
}

async function callStructuredLlm(promptText, llmModel = DEFAULT_LLM_MODEL, reasoningEffort = DEFAULT_REASONING_EFFORT) {
  const preferAgy = isAgyModel(llmModel)
    || String(process.env.FVIDEO_LLM_BACKEND || '').toLowerCase() === 'agy';
  const order = preferAgy
    ? [
        ['agy', () => callAgyStructured(promptText, llmModel, reasoningEffort)],
        ['codex', () => callCodexStructured(promptText, llmModel, reasoningEffort)],
      ]
    : [
        ['codex', () => callCodexStructured(promptText, llmModel, reasoningEffort)],
        ['agy', () => callAgyStructured(promptText, llmModel, reasoningEffort)],
      ];
  const errors = [];
  for (const [name, fn] of order) {
    try {
      return await fn();
    } catch (err) {
      errors.push(`${name}: ${err instanceof Error ? err.message : String(err)}`);
    }
  }
  throw new Error(`本地 LLM 均调用失败（${errors.join(' | ')}）`);
}

function createAgyPiStreamFn(offlineFallback = false, llmModel = DEFAULT_LLM_MODEL, reasoningEffort = DEFAULT_REASONING_EFFORT) {
  return (model, context) => {
    const stream = createAssistantMessageEventStream();
    const baseMessage = () => ({
      role: 'assistant',
      content: [],
      api: model.api,
      provider: model.provider,
      model: model.id,
      usage: { ...EMPTY_USAGE },
      stopReason: 'stop',
      timestamp: Date.now(),
    });

    (async () => {
      try {
        const partial = baseMessage();
        stream.push({ type: 'start', partial });

        let structured;
        if (offlineFallback) {
          const lastMsg = context.messages[context.messages.length - 1];
          const text = lastMsg?.role === 'toolResult'
            ? '已通过 Pi Agent 工具完成上下文同步。'
            : 'Pi Agent 上下文引擎已就绪（离线验证模式）。';
          structured = { reply: text, tool_calls: [] };
        } else {
          const rendered = renderTranscriptForAgy(context);
          structured = await callStructuredLlm(rendered, llmModel, reasoningEffort);
        }

        const toolCalls = Array.isArray(structured.tool_calls) ? structured.tool_calls : [];
        if (toolCalls.length > 0) {
          for (let i = 0; i < toolCalls.length; i++) {
            const tc = toolCalls[i];
            let parsedArgs = {};
            try {
              parsedArgs = tc.arguments_json ? JSON.parse(tc.arguments_json) : {};
            } catch {
              parsedArgs = {};
            }
            const block = {
              type: 'toolCall',
              id: `pi_tc_${Date.now()}_${i}`,
              name: tc.name,
              arguments: parsedArgs,
            };
            const idx = partial.content.length;
            partial.content.push(block);
            stream.push({ type: 'toolcall_start', contentIndex: idx, partial });
            stream.push({ type: 'toolcall_delta', contentIndex: idx, delta: JSON.stringify(parsedArgs), partial });
            stream.push({ type: 'toolcall_end', contentIndex: idx, toolCall: block, partial });
          }
          partial.stopReason = 'toolUse';
          stream.push({ type: 'done', reason: 'toolUse', message: partial });
          stream.end(partial);
          return;
        }

        const replyText = String(structured.reply || '好的，已记录你的需求。');
        const idx = partial.content.length;
        partial.content.push({ type: 'text', text: '' });
        stream.push({ type: 'text_start', contentIndex: idx, partial });
        partial.content[idx].text = replyText;
        stream.push({ type: 'text_delta', contentIndex: idx, delta: replyText, partial });
        stream.push({ type: 'text_end', contentIndex: idx, content: replyText, partial });
        partial.stopReason = 'stop';
        stream.push({ type: 'done', reason: 'stop', message: partial });
        stream.end(partial);
      } catch (err) {
        const errMsg = baseMessage();
        errMsg.stopReason = 'error';
        errMsg.errorMessage = err instanceof Error ? err.message : String(err);
        stream.push({ type: 'error', reason: 'error', error: errMsg });
        stream.end(errMsg);
      }
    })();

    return stream;
  };
}

function buildPiTools(workspaceContext, emittedActions) {
  return [
    {
      name: 'update_workspace_settings',
      label: '更新工作台地区、母版、大模型、视频模型与规格',
      description: '更新 FVideo 左侧工作台的补充卖点(brand_brief)、目标地区(regions)、24条终版母版ID(template_id如P01..P12或Z01..Z12，空字符串表示原创)、导演大模型(llm_model支持Codex如gpt-6.2-sol以及AG反重力如agy:gemini-4-neon/agy:claude-opus-5-5/agy:claude-sonnet-5-5/agy:gemini-4-hydrogen)、推理深度(reasoning_effort如low/medium/high/xhigh)、LibTV视频模型(model_id如seedance_2_5/seedance_2_5_flash/seedance_2_5_draft/magi_2/wan_3_0)、画幅(ratio)、清晰度(resolution)、时长(duration 4~30)、生成音频(enable_sound)、生成数量(count 1/2/4)或每地区条数(variants_per_region)。',
      parameters: obj({
        brand_brief: opt(str()),
        regions: opt(arr(str())),
        template_id: opt(str()),
        llm_model: opt(str()),
        reasoning_effort: opt(str()),
        model_id: opt(str()),
        ratio: opt(str()),
        resolution: opt(str()),
        duration: opt(int()),
        enable_sound: opt(bool()),
        count: opt(int()),
        enable_portrait_check: opt(bool()),
        variants_per_region: opt(int()),
      }),
      execute: async (_toolCallId, params) => {
        const action = { type: 'update_settings', payload: params };
        emittedActions.push(action);
        emit('ui_action', action);
        return {
          content: [{ type: 'text', text: `已同步工作台配置：${JSON.stringify(params)}` }],
          details: params,
        };
      },
    },
    {
      name: 'update_job_script',
      label: '精修某地区文案与提示词',
      description: '修改当前 ADK 批次中指定 job_id 的地区口播文案(copywriting)和/或全能参考视频提示词(video_prompt)。',
      parameters: obj({
        job_id: str(),
        copywriting: opt(str()),
        video_prompt: opt(str()),
      }),
      execute: async (_toolCallId, params) => {
        const action = { type: 'update_job_script', payload: params };
        emittedActions.push(action);
        emit('ui_action', action);
        return {
          content: [{ type: 'text', text: `已更新任务 ${params.job_id} 的文案/提示词` }],
          details: params,
        };
      },
    },
    {
      name: 'launch_adk_production',
      label: '触发 Google ADK 批量量产工作流',
      description: '当用户明确指示开始生成文案或一键批量生视频时调用。plan_only=true 仅生成文案与提示词不扣费；plan_only=false 直接一键全自动生成视频。',
      parameters: obj({
        plan_only: bool(),
        regions: opt(arr(str())),
        brand_brief: opt(str()),
      }),
      execute: async (_toolCallId, params) => {
        const action = { type: 'launch_adk', payload: params };
        emittedActions.push(action);
        emit('ui_action', action);
        return {
          content: [
            {
              type: 'text',
              text: params.plan_only
                ? '已向 Google ADK 量产引擎下发「仅生成多地区文案与提示词」指令。'
                : '已向 Google ADK 量产引擎下发「一键批量导演 & 生视频」指令。',
            },
          ],
          details: params,
        };
      },
    },
    {
      name: 'inspect_batch_status',
      label: '读取当前 ADK 批次与参考锁定状态',
      description: '查询本地 manifest.json 中最新的 Google ADK 量产批次状态、失败原因与当前 4 份参考素材锁定情况。',
      parameters: obj({}),
      execute: async () => {
        const summary = {
          workspace: workspaceContext,
          manifest: readLatestManifestSummary(),
        };
        return {
          content: [{ type: 'text', text: JSON.stringify(summary, null, 2) }],
          details: summary,
        };
      },
    },
  ];
}

function buildSystemPrompt(workspaceContext, llmModel = DEFAULT_LLM_MODEL, reasoningEffort = DEFAULT_REASONING_EFFORT) {
  const manifestSummary = readLatestManifestSummary();
  const engineDesc = isAgyModel(llmModel)
    ? `AG 反重力 · ${resolveAgyModel(llmModel, reasoningEffort)}（via agy CLI，推理深度=${reasoningEffort}）`
    : `${llmModel}（Codex CLI，推理深度 reasoning_effort=${reasoningEffort}）`;
  return `你是 FVideo Mac App（拾花集珠宝 × 主播花花出海翡翠内容工厂）的专属 **Pi Agent 导演助手**。
【当前底层大模型】${engineDesc}（当用户询问当前模型或推理深度时，直接如实告知此信息，切勿误报旧型号）。

【拾花集 2.1 SOP 核心业务规范】
- 品牌与主营：拾花集珠宝（繁体：拾花集珠寶），广东源头直营 3000㎡ 拱顶天然翡翠大展厅（飘花手镯、光滑无凹槽高冰平安扣、扁平浅浮雕净瓶观音/大肚笑佛、彩虹蛋面钻戒）；主角花花是「真实喜欢翡翠的顾客/姐妹分享者」视角（柜台外侧，绝不写死服装、绝不戴领夹麦）。**品类铁律：翡翠是翡翠，玉通常指和田玉，两回事严禁混为一谈，口播绝不可出现「爱玉/玉友/买玉/挑好玉/玉石」**！
- 前 3 秒硬铁律：口播前 3 秒（前 16 字内）必须包含明确的目标地区/城市标识，画面配当地地标+强动态动作，严禁普通商场探店套话或开场品牌自报。
- 口播禁用词黑名单：严禁「中国台湾、四会、图册、A货、溢价、评论区扣、千平、工厂价、家人们」及任何阿拉伯数字（全部写中文汉字，如六六六、加一、三百坪）；结尾必须带「拾花集珠宝，拾花集里，拾美好」。
- 视觉零穿帮：全程无背景音乐（no music）、纯画外音旁白、最后留 1.5–2s 闭唇微笑定格、仅左手腕单戴一只飘花手镯右手空腕、配角过肩不露正脸、翡翠满盘静止不自转、尾镜翻实体《拾花集珠寶》高清画册 + 指向屏幕下方留言区。
- 24 套终版母版库与 3/4 要素灵活兼容：已内置老彭 12 条（P01–P12）与张圆圆 12 条（Z01–Z12）2.1 终版母版；可通过 update_workspace_settings(template_id="Z05") 选定母版（台湾零等待直载终版，其余 10 国按母版一键跨国本土化裂变）；提交 LibTV 时自动按提示词兼容 3 要素（花花+大厅+音频）或 4 要素（加门头），左侧 4 个上传槽位无需改动。
- 支持 10+ 市场本土化（台湾、新加坡、香港、马来西亚、越南、泰国、加拿大、澳大利亚、美国、英国、全球华人）与 LibTV 全部主力视频模型（Seedance 2.5 / Seedance 2.5 Flash / Seedance 2.5 样片模式 / MAGI-2 / Wan 3.0）。

你的职责分工：
1. **Pi Agent（你）** 负责多轮沟通、打磨拾花集 2.1 SOP 卖点与口播文案、帮用户切换大模型/推理深度/LibTV视频模型/地区/时长，或直接精修单条任务文案与提示词；
2. **Google ADK 工作流引擎** 负责后台并行出文案、执行 2.1 SOP 确定性质检门禁（前3秒地区标识/发音黑名单/无阿拉伯数字/4参考锁定）并提交 LibTV 批量生视频。

规则：
- 仅执行纯文本对话或调用已注册的 Pi Agent 工具，严禁编造不存在的视频文件。
- 当用户要求切换模型/推理深度/地区/时长/视频模型，或说“先生成文案看看/批量生视频”时，主动调用对应 Pi 工具同步到工作台。
- 回答简洁干练、有导演视角，中文回复。

【当前 FVideo 工作台实时快照】
${JSON.stringify(workspaceContext, null, 2)}

【当前最新 Google ADK 量产批次摘要】
${JSON.stringify(manifestSummary, null, 2)}`;
}

async function handleChat(payloadPath) {
  const payload = JSON.parse(fs.readFileSync(payloadPath, 'utf8'));
  const userMessage = String(payload.message || '').trim();
  if (!userMessage) throw new Error('消息内容不能为空');

  const workspaceContext = payload.workspace_context || {};
  const llmModel = String(payload.llm_model || workspaceContext.llm_model || DEFAULT_LLM_MODEL);
  const reasoningEffort = String(payload.reasoning_effort || workspaceContext.reasoning_effort || DEFAULT_REASONING_EFFORT);
  const offlineFallback = Boolean(payload.offline_fallback);
  const session = loadSession();
  const emittedActions = [];
  const usedTools = [];

  // Keep last 16 Pi messages for bounded context window while preserving history
  const recentPiMessages = session.piMessages.slice(-16);

  const activePiModel = {
    ...PI_MODEL,
    id: llmModel,
    name: `${llmModel} (${reasoningEffort})`,
  };

  const agent = new Agent({
    initialState: {
      systemPrompt: buildSystemPrompt(workspaceContext, llmModel, reasoningEffort),
      model: activePiModel,
      tools: buildPiTools(workspaceContext, emittedActions),
      messages: recentPiMessages,
    },
    streamFn: createAgyPiStreamFn(offlineFallback, llmModel, reasoningEffort),
    toolExecution: 'sequential',
  });

  agent.subscribe((ev) => {
    if (ev.type === 'tool_execution_start') {
      usedTools.push(ev.toolName);
      emit('tool_call', { name: ev.toolName, args: ev.args });
    }
  });

  await agent.prompt(userMessage);
  await agent.waitForIdle();

  const finalMessages = agent.state.messages || [];
  const lastAssistant = [...finalMessages].reverse().find((m) => m.role === 'assistant');
  if (lastAssistant?.stopReason === 'error') {
    throw new Error(lastAssistant.errorMessage || 'Pi Agent 对话失败');
  }

  const assistantText = (lastAssistant?.content || [])
    .filter((b) => b.type === 'text')
    .map((b) => b.text)
    .join('\n')
    .trim() || '已完成处理。';

  const now = new Date().toISOString();
  const userUiMsg = { id: `u_${Date.now()}`, role: 'user', text: userMessage, timestamp: now, toolCalls: [] };
  const assistantUiMsg = {
    id: `a_${Date.now() + 1}`,
    role: 'assistant',
    text: assistantText,
    timestamp: now,
    toolCalls: usedTools,
  };

  // Persist serializable non-system Pi transcript messages for multi-turn continuity
  const persistablePi = finalMessages.filter((m) => m.role !== 'system').slice(-24);
  const nextSession = {
    version: 1,
    uiMessages: [...session.uiMessages, userUiMsg, assistantUiMsg].slice(-60),
    piMessages: persistablePi,
  };
  saveSession(nextSession);

  emit('assistant_reply', {
    message: assistantUiMsg,
    actions: emittedActions,
    total_context_messages: persistablePi.length,
  });
}

function main() {
  const args = process.argv.slice(2);
  const cmd = args[0];
  if (cmd === 'history') {
    const session = loadSession();
    emit('history', { ok: true, messages: session.uiMessages });
    return;
  }
  if (cmd === 'reset') {
    saveSession({ version: 1, uiMessages: [], piMessages: [] });
    emit('reset_done', { ok: true });
    return;
  }
  if (cmd === 'chat') {
    const idx = args.indexOf('--payload');
    const payloadPath = idx >= 0 ? args[idx + 1] : null;
    if (!payloadPath) {
      emit('error', { ok: false, message: '缺少 --payload 参数' });
      process.exit(1);
    }
    handleChat(payloadPath).catch((err) => {
      emit('error', { ok: false, message: err instanceof Error ? err.message : String(err) });
      process.exit(1);
    });
    return;
  }
  emit('error', { ok: false, message: `未知命令：${cmd}` });
  process.exit(1);
}

main();
