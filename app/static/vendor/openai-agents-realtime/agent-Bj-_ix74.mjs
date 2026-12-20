import { Agent as e, ApplyPatchOperation as t, Capability as n, Manifest as r, SANDBOX_AGENT_BRAND as i, UserError as a, applyPatchTool as o, boolean as s, cloneManifest as c, encodeUint8ArrayToBase64 as l, isRecord as u, normalizeUser as d, number as f, object as p, prompt as m, requireBoundSession as h, string as g, tool as _, withSandboxSpan as v } from "./agent-qfXK-nx1.mjs";
// ../agents-core/dist/sandbox/capabilities/transport.mjs
function ee(e) {
	return !e || !(typeof e == "object" && e && "constructor" in e && typeof e.constructor == "function" ? e.constructor.name : "").includes("ChatCompletions");
}
function y(e) {
	return b(e);
}
function b(e) {
	return e ? !(typeof e == "object" && e && "constructor" in e && typeof e.constructor == "function" ? e.constructor.name : "").includes("ChatCompletions") : !1;
}
// ../agents-core/dist/sandbox/capabilities/compaction.mjs
var x = class {}, S = class extends x {
	thresholdRatio;
	fallbackThreshold;
	constructor(e = .9, t = 24e4) {
		if (super(), !Number.isFinite(e) || e < 0 || e > 1) throw new a("DynamicCompactionPolicy.thresholdRatio must be a finite number between 0 and 1.");
		this.thresholdRatio = e, this.fallbackThreshold = t;
	}
	compactThreshold(e) {
		if (!e) return this.fallbackThreshold;
		let t = C.forModel(e);
		return t ? Math.floor(t.contextWindow * this.thresholdRatio) : this.fallbackThreshold;
	}
}, C = class e {
	contextWindow;
	constructor(e) {
		this.contextWindow = e;
	}
	static forModel(t) {
		for (let n of T(t)) {
			if (E.has(n)) return new e(0xffc18);
			if (D.has(n)) return new e(4e5);
			if (O.has(n)) return new e(2e5);
			if (k.has(n)) return new e(128e3);
		}
	}
}, te = class extends n {
	type = "compaction";
	policy;
	constructor(e = new S()) {
		super(), this.policy = e;
	}
	samplingParams(e) {
		if (e.modelInstance && !ee(e.modelInstance)) return {};
		let t = typeof e.model == "string" ? e.model : void 0;
		return { context_management: [{
			type: "compaction",
			compact_threshold: this.policy.compactThreshold(t)
		}] };
	}
	processContext(e) {
		let t = -1;
		for (let n = 0; n < e.length; n += 1) e[n].type === "compaction" && (t = n);
		return t === -1 ? e : e.slice(t);
	}
};
function w(e = {}) {
	return new te(e.policy);
}
function T(e) {
	let t = e.trim();
	if (!t) return [];
	let n = (t.includes("/") ? t.slice(t.lastIndexOf("/") + 1) : t).toLowerCase(), r = n.replace(/-\d{4}-\d{2}-\d{2}$/u, "");
	return [.../* @__PURE__ */ new Set([n, r])];
}
var E = /* @__PURE__ */ new Set([
	"gpt-6-astra",
	"gpt-6-sol",
	"gpt-6-luna",
	"gpt-6.1-sol",
	"gpt-5.6",
	"gpt-5.6-sol",
	"gpt-5.6-terra",
	"gpt-5.6-luna",
	"gpt-5.4",
	"gpt-5.4-2026-03-05",
	"gpt-5.4-pro",
	"gpt-5.4-pro-2026-03-05",
	"gpt-4.1",
	"gpt-4.1-2025-04-14",
	"gpt-4.1-mini",
	"gpt-4.1-mini-2025-04-14",
	"gpt-4.1-nano",
	"gpt-4.1-nano-2025-04-14"
]), D = /* @__PURE__ */ new Set([
	"gpt-5",
	"gpt-5-codex",
	"gpt-5-mini",
	"gpt-5-nano",
	"gpt-5-pro",
	"gpt-5.1",
	"gpt-5.1-codex",
	"gpt-5.1-codex-max",
	"gpt-5.1-codex-mini",
	"gpt-5.2",
	"gpt-5.2-codex",
	"gpt-5.2-codex-cyber",
	"gpt-5.2-pro",
	"gpt-5.3-codex",
	"gpt-5.3-codex-spark",
	"gpt-5.4-mini",
	"gpt-5.4-nano"
]), O = /* @__PURE__ */ new Set([
	"codex-mini-latest",
	"o1",
	"o1-2024-12-17",
	"o1-pro",
	"o3",
	"o3-2025-04-16",
	"o3-mini",
	"o3-pro",
	"o3-deep-research",
	"o4-mini",
	"o4-mini-2025-04-16",
	"o4-mini-deep-research"
]), k = /* @__PURE__ */ new Set([
	"gpt-4o",
	"gpt-4o-2024-08-06",
	"gpt-4o-mini",
	"gpt-4o-mini-2024-07-18",
	"gpt-5-chat-latest",
	"gpt-5.1-chat-latest",
	"gpt-5.2-chat-latest",
	"gpt-5.3-chat-latest"
]), ne = {
	type: "object",
	properties: {
		patch: {
			type: "string",
			description: "A freeform apply_patch payload wrapped in *** Begin Patch and *** End Patch."
		},
		operation: {
			type: "object",
			description: "A single structured apply_patch operation."
		},
		operations: {
			type: "array",
			items: { type: "object" },
			description: "Structured apply_patch operations to apply in order."
		},
		command: {
			type: "array",
			description: "Optional [\"apply_patch\", patch] command tuple form."
		},
		type: {
			type: "string",
			enum: [
				"create_file",
				"update_file",
				"delete_file"
			],
			description: "The patch operation to apply."
		},
		path: {
			type: "string",
			description: "The sandbox file path to patch."
		},
		diff: {
			type: "string",
			description: "The V4A patch diff for create_file and update_file operations."
		},
		moveTo: {
			type: "string",
			description: "Optional destination path for update_file move operations."
		}
	},
	required: [],
	additionalProperties: !0
}, A = "*** Begin Patch", j = "*** End Patch", M = "*** Add File: ", N = "*** Delete File: ", P = "*** Update File: ", F = "*** Move to: ";
function I(e) {
	if (e instanceof Error) return e.message || e.toString();
	try {
		return JSON.stringify(e);
	} catch {
		return String(e);
	}
}
function L(e) {
	if (typeof e == "string") return e;
	let t = e.image;
	if (typeof t == "string") return t;
	if (!u(t)) return "No image data was returned by the sandbox session.";
	let n = t;
	return typeof n.url == "string" ? n.url : typeof n.fileId == "string" ? `OpenAI file reference: ${n.fileId}` : typeof n.data == "string" ? `data:${typeof n.mediaType == "string" ? n.mediaType : "application/octet-stream"};base64,${n.data}` : n.data instanceof Uint8Array ? `data:${typeof n.mediaType == "string" ? n.mediaType : "application/octet-stream"};base64,${l(n.data)}` : "No image data was returned by the sandbox session.";
}
function R(e, t) {
	let n = I(t);
	return /not found/iu.test(n) ? `image path \`${e}\` was not found` : /not a file/iu.test(n) ? `image path \`${e}\` is not a file` : /exceeds the 10 MB limit|exceeded the allowed size/iu.test(n) ? `image path \`${e}\` exceeded the allowed size of 10MB; resize or compress the image and try again` : /unsupported image format|not a supported image/iu.test(n) ? `image path \`${e}\` is not a supported image file` : `unable to read image at \`${e}\`: ${t instanceof Error ? t.name : typeof t}`;
}
function z(e) {
	let t = e.trimStart();
	if (t.startsWith(A)) return H(t);
	let n;
	try {
		n = JSON.parse(e);
	} catch (e) {
		return {
			ok: !1,
			error: `Invalid apply_patch JSON: ${I(e)}`
		};
	}
	return B(n);
}
function B(e) {
	if (typeof e == "string") return H(e);
	if (Array.isArray(e)) return V(e);
	if (!u(e)) return {
		ok: !1,
		error: "apply_patch input must be an object or array."
	};
	if (typeof e.patch == "string") return H(e.patch);
	if (Array.isArray(e.command)) {
		let [t, n] = e.command;
		if (t === "apply_patch" && typeof n == "string") return H(n);
	}
	return Array.isArray(e.operations) ? V(e.operations) : e.operation === void 0 ? V([e]) : V([e.operation]);
}
function V(e) {
	let n = [];
	for (let r of e) {
		let e = t.safeParse(r);
		if (!e.success) return {
			ok: !1,
			error: `Invalid apply_patch operation: ${e.error.message}`
		};
		n.push(e.data);
	}
	return n.length === 0 ? {
		ok: !1,
		error: "apply_patch input must include an operation."
	} : {
		ok: !0,
		operations: n
	};
}
function H(e) {
	let t = e.split(/\r?\n/);
	if (t.at(-1) === "" && t.pop(), t[0] !== A) return {
		ok: !1,
		error: `apply_patch input must start with "${A}".`
	};
	if (t.length < 2 || t.at(-1) !== j) return {
		ok: !1,
		error: `apply_patch input must end with "${j}".`
	};
	let n = [], r = 1;
	for (; r < t.length - 1;) {
		let e = t[r], i;
		if (e.startsWith(M)) i = U(t, r);
		else if (e.startsWith(N)) i = W(t, r);
		else if (e.startsWith(P)) i = G(t, r);
		else return {
			ok: !1,
			error: `Invalid apply_patch file operation header: ${e}`
		};
		if ("error" in i) return {
			ok: !1,
			error: i.error
		};
		n.push(i.operation), r = i.nextIndex;
	}
	return n.length === 0 ? {
		ok: !1,
		error: "apply_patch input must include at least one file operation."
	} : {
		ok: !0,
		operations: n
	};
}
function U(e, t) {
	let n = K(e[t], M);
	if (!n) return { error: `Missing path in apply_patch header: ${e[t]}` };
	t += 1;
	let r = [];
	for (; t < e.length - 1 && !q(e[t]);) {
		let n = e[t];
		if (!n.startsWith("+")) return { error: `Invalid Add File line: ${n}` };
		r.push(n), t += 1;
	}
	return r.length === 0 ? { error: `Add File patch for ${n} must include at least one + line.` } : {
		operation: {
			type: "create_file",
			path: n,
			diff: J(r)
		},
		nextIndex: t
	};
}
function W(e, t) {
	let n = K(e[t], N);
	return n ? (t += 1, t < e.length - 1 && !q(e[t]) ? { error: `Delete File patch for ${n} must not include a diff.` } : {
		operation: {
			type: "delete_file",
			path: n
		},
		nextIndex: t
	}) : { error: `Missing path in apply_patch header: ${e[t]}` };
}
function G(e, t) {
	let n = K(e[t], P);
	if (!n) return { error: `Missing path in apply_patch header: ${e[t]}` };
	t += 1;
	let r;
	if (t < e.length - 1 && e[t].startsWith(F)) {
		let n = K(e[t], F);
		if (!n) return { error: `Missing path in apply_patch header: ${e[t]}` };
		r = n, t += 1;
	}
	let i = [];
	for (; t < e.length - 1 && !q(e[t]);) i.push(e[t]), t += 1;
	return i.length === 0 && !r ? { error: `Update File patch for ${n} must include a hunk.` } : {
		operation: {
			type: "update_file",
			path: n,
			diff: i.length > 0 ? J(i) : "",
			...r ? { moveTo: r } : {}
		},
		nextIndex: t
	};
}
function K(e, t) {
	return e.slice(t.length).trim() || null;
}
function q(e) {
	return e.startsWith(M) || e.startsWith(N) || e.startsWith(P);
}
function J(e) {
	return `${e.join("\n")}\n`;
}
async function Y(e, t, n) {
	let r;
	try {
		switch (t.type) {
			case "create_file":
				r = await e.createFile(t, n);
				break;
			case "update_file":
				r = await e.updateFile(t, n);
				break;
			case "delete_file":
				r = await e.deleteFile(t, n);
				break;
			default: return "Unsupported apply_patch operation.";
		}
	} catch (e) {
		return `Failed to apply patch: ${I(e)}`;
	}
	return r?.status === "failed" ? r.output ? `Patch failed: ${r.output}` : "Patch failed." : r?.output ?? "Patch applied.";
}
async function X(e, t, n) {
	let r = [];
	for (let i of t) {
		let t = await Y(e, i, { ...n });
		t && r.push(t);
	}
	return r.join("\n") || "Patch applied.";
}
function Z(e) {
	return {
		type: "function",
		name: "apply_patch",
		description: "Applies a create, update, move, or delete file patch in the sandbox workspace. Accepts a freeform patch string or structured apply_patch operations.",
		parameters: ne,
		strict: !1,
		deferLoading: !1,
		needsApproval: async () => !1,
		isEnabled: async () => !0,
		invoke: async (t, n, r) => {
			let i = z(n);
			if (!i.ok) return i.error;
			let a = r?.toolCall?.callId;
			return await X(e, i.operations, {
				runContext: t,
				...a === void 0 ? {} : { toolCallId: a }
			});
		}
	};
}
var re = class extends n {
	type = "filesystem";
	configureTools;
	constructor(e = {}) {
		super(), this.configureTools = e.configureTools;
	}
	tools() {
		let e = h(this.type, this._session), t = e.createEditor?.(this._runAs);
		if (!t) throw new a("Filesystem sandbox sessions must provide createEditor().");
		let n = this._workspaceScope?.cwd ? ie(t, this._workspaceScope) : t, r = [], i = async (t, n) => {
			if (!e.viewImage) throw new a("Filesystem sandbox sessions must provide viewImage().");
			let r = this._workspaceScope?.anchor(t) ?? t;
			try {
				return await v("sandbox.view_image", {
					path: r,
					run_as: this._runAs
				}, async () => await e.viewImage({
					path: r,
					runAs: this._runAs
				}), this.tracingParent(n));
			} catch (e) {
				return R(t, e);
			}
		};
		return b(this._modelInstance) ? r.push(_({
			name: "view_image",
			description: "Returns an image output from a path in the sandbox workspace or an explicitly granted sandbox path.",
			parameters: p({ path: g().describe("Path to an image file in the sandbox workspace or an explicitly granted sandbox path") }),
			execute: async ({ path: e }, t, n) => await i(e, n)
		})) : r.push(_({
			name: "view_image",
			description: "Returns an image from a path in the sandbox workspace or an explicitly granted sandbox path as a data URL or reference string.",
			parameters: p({ path: g().describe("Path to an image file in the sandbox workspace or an explicitly granted sandbox path") }),
			execute: async ({ path: e }, t, n) => L(await i(e, n))
		})), y(this._modelInstance) ? r.push(o({
			name: "apply_patch",
			editor: n
		})) : r.push(Z(n)), this.configureTools ? this.configureTools([...r]) : r;
	}
};
function ie(e, t) {
	return {
		createFile: async (n, r) => await e.createFile({
			...n,
			path: t.anchor(n.path)
		}, r),
		updateFile: async (n, r) => await e.updateFile({
			...n,
			path: t.anchor(n.path),
			...n.moveTo ? { moveTo: t.anchor(n.moveTo) } : {}
		}, r),
		deleteFile: async (n, r) => await e.deleteFile({
			...n,
			path: t.anchor(n.path)
		}, r)
	};
}
function ae(e = {}) {
	return new re(e);
}
// ../agents-core/dist/sandbox/shared/shellExit.mjs
var Q = /* @__PURE__ */ new WeakMap();
async function $(e, t, n, r) {
	if (!e || e.spanId === "no-op") return Reflect.apply(r, t, [n]);
	let i = {
		session: t,
		method: r
	};
	Q.set(n, i);
	try {
		let a = await Reflect.apply(r, t, [n]);
		if (i.code !== void 0) try {
			e.spanData.data = {
				...e.spanData.data,
				exit_code: i.code,
				"process.exit.code": i.code
			};
		} catch {}
		return a;
	} finally {
		Q.delete(n);
	}
}
// ../agents-core/dist/sandbox/capabilities/shell.mjs
var oe = 1e4, se = 250, ce = "When using the shell:\n- Use `exec_command` for shell execution.\n- If available, use `write_stdin` to interact with or poll running sessions.\n- To interrupt a long-running process via `write_stdin`, start it with `tty=true` and send Ctrl-C (`\\u0003`).\n- Prefer `rg` and `rg --files` for text/file discovery when available.\n- Avoid using Python scripts just to print large file chunks.", le = class extends n {
	type = "shell";
	configureTools;
	constructor(e = {}) {
		super(), this.configureTools = e.configureTools;
	}
	tools() {
		let e = h(this.type, this._session);
		if (!e.execCommand) throw new a("Shell sandbox sessions must provide execCommand().");
		let t = [_({
			name: "exec_command",
			description: "Runs a command in a PTY, returning output or a session ID for ongoing interaction.",
			parameters: p({
				cmd: g().min(1).describe("Shell command to execute."),
				workdir: g().optional().describe("Optional working directory to run the command in; defaults to the turn cwd."),
				shell: g().optional().describe("Shell binary to launch. Defaults to the user's default shell."),
				login: s().default(!0).describe("Whether to run the shell with -l/-i semantics. Defaults to true."),
				tty: s().default(!1).describe("Whether to allocate a TTY for the command. Defaults to false (plain pipes); set to true to open a PTY and access TTY process."),
				yield_time_ms: f().int().min(0).default(oe).describe("How long to wait (in milliseconds) for output before yielding."),
				max_output_tokens: f().int().min(1).optional().describe("Maximum number of tokens to return. Excess output will be truncated.")
			}),
			execute: async ({ cmd: t, workdir: n, shell: r, login: i, tty: a, yield_time_ms: o, max_output_tokens: s }, c, l) => {
				let u = this._workspaceScope?.anchor(n) ?? n;
				return await v("sandbox.exec", {
					cmd: t,
					workdir: u,
					shell: r,
					login: i,
					tty: a,
					run_as: this._runAs
				}, async (n) => {
					let c = {
						cmd: t,
						workdir: u,
						shell: r,
						login: i,
						tty: a,
						yieldTimeMs: o,
						maxOutputTokens: s,
						runAs: this._runAs
					};
					return $(n, e, c, e.execCommand);
				}, this.tracingParent(l));
			}
		})];
		return e.supportsPty?.() && e.writeStdin && t.push(_({
			name: "write_stdin",
			description: "Writes characters to an existing unified exec session and returns recent output.",
			parameters: p({
				session_id: f().int().describe("Identifier of the running unified exec session."),
				chars: g().default("").describe("Bytes to write to stdin (may be empty to poll)."),
				yield_time_ms: f().int().min(0).default(se).describe("How long to wait (in milliseconds) for output before yielding."),
				max_output_tokens: f().int().min(1).optional().describe("Maximum number of tokens to return. Excess output will be truncated.")
			}),
			execute: async ({ session_id: t, chars: n, yield_time_ms: r, max_output_tokens: i }, a, o) => await v("sandbox.write_stdin", { session_id: t }, async (a) => $(a, e, {
				sessionId: t,
				chars: n,
				yieldTimeMs: r,
				maxOutputTokens: i
			}, e.writeStdin), this.tracingParent(o))
		})), this.configureTools ? this.configureTools([...t]) : t;
	}
	instructions() {
		return ce;
	}
};
function ue(e = {}) {
	return new le(e);
}
m`
A skill is a set of local instructions to follow that is stored in a \`SKILL.md\` file. Below is the list of skills that can be used. Each entry includes a name, description, and file path so you can open the source for full instructions when using a specific skill.
`, m`
### How to use skills
- Discovery: The list above is the skills available in this session (name + description + file path). Skill bodies live on disk at the listed paths.
- Trigger rules: If the user names a skill (with \`$SkillName\` or plain text) OR the task clearly matches a skill's description shown above, you must use that skill for that turn. Multiple mentions mean use them all. Do not carry skills across turns unless re-mentioned.
- Missing/blocked: If a named skill isn't in the list or the path can't be read, say so briefly and continue with the best fallback.
- How to use a skill (progressive disclosure):
  1) After deciding to use a skill, open its \`SKILL.md\`. Read only enough to follow the workflow.
  2) If \`SKILL.md\` points to extra folders such as \`references/\`, load only the specific files needed for the request; don't bulk-load everything.
  3) If \`scripts/\` exist, prefer running or patching them instead of retyping large code blocks.
  4) If \`assets/\` or templates exist, reuse them instead of recreating from scratch.
- Coordination and sequencing:
  - If multiple skills apply, choose the minimal set that covers the request and state the order you'll use them.
  - Announce which skill(s) you're using and why (one short line). If you skip an obvious skill, say why.
- Context hygiene:
  - Keep context small: summarize long sections instead of pasting them; only load extra files when needed.
  - Avoid deep reference-chasing: prefer opening only files directly linked from \`SKILL.md\` unless you're blocked.
  - When variants exist (frameworks, providers, domains), pick only the relevant reference file(s) and note that choice.
- Safety and fallback: If a skill can't be applied cleanly (missing files, unclear instructions), state the issue, pick the next-best approach, and continue.
`, m`
### How to use skills
- Discovery: The list above is the skill index available in this session (name + description + workspace path). In lazy mode, those paths are loaded on demand instead of being present up front.
- Trigger rules: If the user names a skill (with \`$SkillName\` or plain text) OR the task clearly matches a skill's description shown above, you must use that skill for that turn. Multiple mentions mean use them all. Do not carry skills across turns unless re-mentioned.
- Missing/blocked: If a named skill isn't in the list or the path can't be read, say so briefly and continue with the best fallback.
- How to use a skill (progressive disclosure):
  1) After deciding to use a lazy skill, call \`load_skill\` for that skill first, then open its \`SKILL.md\`.
  2) If \`SKILL.md\` points to extra folders such as \`references/\`, load only the specific files needed for the request; don't bulk-load everything.
  3) If \`scripts/\` exist, prefer running or patching them instead of retyping large code blocks.
  4) If \`assets/\` or templates exist, reuse them instead of recreating from scratch.
- Coordination and sequencing:
  - If multiple skills apply, choose the minimal set that covers the request and state the order you'll use them.
  - Announce which skill(s) you're using and why (one short line). If you skip an obvious skill, say why.
- Context hygiene:
  - Keep context small: summarize long sections instead of pasting them; only load extra files when needed.
  - Avoid deep reference-chasing: prefer opening only files directly linked from \`SKILL.md\` unless you're blocked.
  - When variants exist (frameworks, providers, domains), pick only the relevant reference file(s) and note that choice.
- Safety and fallback: If a skill can't be applied cleanly (missing files, unclear instructions), state the issue, pick the next-best approach, and continue.
`;
// ../agents-core/dist/sandbox/capabilities/index.mjs
function de() {
	return [
		ae(),
		ue(),
		w()
	];
}
var fe = { default: de }, pe = class t extends e {
	[i] = !0;
	defaultManifest;
	baseInstructions;
	capabilities;
	runAs;
	runtimeManifest;
	constructor(e) {
		if (super(e), e.baseInstructions !== void 0 && typeof e.baseInstructions != "string" && typeof e.baseInstructions != "function") throw TypeError("SandboxAgent baseInstructions must be a string or function.");
		this.defaultManifest = e.defaultManifest ? c(e.defaultManifest) : void 0, this.baseInstructions = e.baseInstructions, this.capabilities = e.capabilities ?? fe.default(), this.runAs = me(e.runAs), this.runtimeManifest = this.defaultManifest ?? new r();
	}
	clone(e) {
		return new t({
			name: e.name ?? this.name,
			instructions: e.instructions ?? this.instructions,
			prompt: e.prompt ?? this.prompt,
			handoffDescription: e.handoffDescription ?? this.handoffDescription,
			handoffs: e.handoffs ?? this.handoffs,
			model: e.model ?? this.model,
			modelSettings: e.modelSettings ?? this.modelSettings,
			tools: e.tools ?? this.tools,
			mcpServers: e.mcpServers ?? this.mcpServers,
			mcpConfig: e.mcpConfig ?? this.mcpConfig,
			inputGuardrails: e.inputGuardrails ?? this.inputGuardrails,
			outputGuardrails: e.outputGuardrails ?? this.outputGuardrails,
			outputType: e.outputType ?? this.outputType,
			toolUseBehavior: e.toolUseBehavior ?? this.toolUseBehavior,
			resetToolChoice: e.resetToolChoice ?? this.resetToolChoice,
			defaultManifest: e.defaultManifest ?? this.defaultManifest,
			baseInstructions: e.baseInstructions ?? this.baseInstructions,
			capabilities: e.capabilities ?? this.capabilities,
			runAs: e.runAs ?? this.runAs
		});
	}
};
function me(e) {
	if (e !== void 0) {
		if (typeof e == "string") {
			let t = e.trim();
			if (!t) throw TypeError("SandboxAgent runAs must be non-empty.");
			return t;
		}
		return d(e);
	}
}
export { pe as SandboxAgent };

