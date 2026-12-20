import { Agent as e, BrowserEventEmitter as t, EventEmitterDelegate as n, ModelBehaviorError as r, OutputGuardrailTripwireTriggered as i, RunContext as a, RunToolApprovalItem as o, TokenDetails as s, Usage as c, UserError as l, _enum as u, addTraceProcessor as d, any as f, array as p, bindMcpApprovalRequests as m, boolean as h, clearMcpApprovalCalls as g, defaultProcessor as _, defineOutputGuardrail as v, discriminatedUnion as y, getBoundToolInvocationRejectionMessage as b, getFunctionToolApprovalInput as ee, getHostedMcpApprovalToolName as te, getLogger as ne, getMcpServerExternalName as x, getSafeErrorType as re, getToolInvocationApproval as ie, getToolInvocationRejectionMessage as ae, getTransferMessage as oe, hasDynamicFunctionToolApprovalPolicy as se, hasInspectableFunctionToolArguments as ce, invokeFunctionTool as le, isBrowserEnvironment as ue, isTracingDisabledByEnvironment as de, isZodObject as fe, literal as S, logModelActionError as pe, logToolActionDebug as me, logToolActionError as C, normalizeHostedMcpRequireApproval as he, number as w, object as T, prepareFunctionToolInput as ge, record as _e, registerFunctionToolInvocation as ve, runToolInputGuardrails as E, runToolOutputGuardrails as ye, setFunctionToolPreparedInput as be, setSensitiveDataLoggingEnabled as xe, string as D, toSmartString as O, tool as Se, validateHandoffToolInvocation as Ce, validateToolInvocationApproval as k, validateToolInvocationName as A } from "./agent-qfXK-nx1.mjs";
// dist/metadata.mjs
var j = {
	name: "@openai/agents-realtime",
	version: "0.24.0",
	versions: {
		"@openai/agents-realtime": "0.24.0",
		"@openai/agents-core": "workspace:*",
		openai: "^7.71.0"
	}
}, we = 1e4, Te = 1e4, M = ne("openai-agents:mcp-servers");
function N(e) {
	return M.dontLogToolData ? "MCP server" : `MCP server '${x(e.name)}'`;
}
var Ee = class {
	server;
	connectTimeoutMs;
	closeTimeoutMs;
	onCloseSettled;
	queue = [];
	draining = !1;
	done = !1;
	closing = null;
	closeResult = null;
	constructor(e, t, n, r) {
		this.server = e, this.connectTimeoutMs = t, this.closeTimeoutMs = n, this.onCloseSettled = r;
	}
	get isDone() {
		return this.done;
	}
	connect() {
		return this.submit("connect", this.connectTimeoutMs);
	}
	async close() {
		if (!this.done) {
			if (this.closeResult) return this.closeResult;
			if (this.closing) {
				let e = this.closing;
				try {
					await I(e.task, this.closeTimeoutMs, P("close", this.server, this.closeTimeoutMs));
					return;
				} catch (t) {
					if (!e.settled) throw t;
					this.closing === e && (this.closing = null);
				}
			}
			return this.submit("close", this.closeTimeoutMs);
		}
	}
	submit(e, t) {
		if (this.done) return Promise.reject(F(this.server));
		if (this.closeResult || this.closing) return e === "close" && this.closeResult ? this.closeResult : Promise.reject(Oe(this.server));
		let n, r, i = new Promise((e, t) => {
			n = e, r = t;
		}), a = {
			action: e,
			timeoutMs: t,
			resolve: n,
			reject: r
		};
		return e === "close" && (this.closeResult = i), this.queue.push(a), this.drain(), i;
	}
	async drain() {
		if (!this.draining) {
			for (this.draining = !0; this.queue.length > 0;) {
				let e = this.queue.shift();
				if (!e) continue;
				let t = e.action === "close", n = null;
				try {
					if (e.action === "connect") await ke(() => this.server.connect(), e.timeoutMs, P("connect", this.server, e.timeoutMs));
					else {
						let t = this.server.close(), n = De(t, (e) => {
							this.closing === n && (e || (this.done = !0), this.onCloseSettled(e));
						});
						this.closing = n, await I(t, e.timeoutMs, P("close", this.server, e.timeoutMs));
					}
					e.resolve();
				} catch (r) {
					let i = L(r);
					e.reject(i), t && (n = i);
				}
				if (t) {
					let e = n ?? F(this.server);
					for (; this.queue.length > 0;) {
						let t = this.queue.shift();
						t && t.reject(e);
					}
					this.closeResult = null, n || (this.done = !0);
					break;
				}
			}
			this.draining = !1;
		}
	}
};
(class e {
	allServers;
	connectedServerSet = /* @__PURE__ */ new Set();
	failedServers = [];
	failedServerSet = /* @__PURE__ */ new Set();
	errorsByServer = /* @__PURE__ */ new Map();
	suppressedAbortFailures = /* @__PURE__ */ new Set();
	workers = /* @__PURE__ */ new Map();
	serialCloseTasks = /* @__PURE__ */ new Map();
	lifecycleTail = Promise.resolve();
	connectTimeoutMs;
	closeTimeoutMs;
	dropFailed;
	strict;
	suppressAbortError;
	connectInParallel;
	static {
		let e = Symbol.asyncDispose;
		e && Object.defineProperty(this.prototype, e, {
			value: function() {
				return this.close();
			},
			configurable: !0
		});
	}
	constructor(e, t) {
		this.allServers = R(e), this.connectTimeoutMs = t?.connectTimeoutMs === void 0 ? we : t.connectTimeoutMs, this.closeTimeoutMs = t?.closeTimeoutMs === void 0 ? Te : t.closeTimeoutMs, this.dropFailed = t?.dropFailed ?? !0, this.strict = t?.strict ?? !1, this.suppressAbortError = t?.suppressAbortError ?? !0, this.connectInParallel = t?.connectInParallel ?? !1;
	}
	static async open(t, n) {
		let r = new e(t, n);
		return M.debug(`Opening MCPServers with ${r.allServers.length} server(s).`), await r.connectAll(), r;
	}
	get all() {
		return [...this.allServers];
	}
	get active() {
		return this.dropFailed ? this.allServers.filter((e) => this.connectedServerSet.has(e)) : [...this.allServers];
	}
	get failed() {
		return [...this.failedServers];
	}
	get errors() {
		return new Map(this.errorsByServer);
	}
	async reconnect(e = {}) {
		return this.enqueueLifecycle(() => this.reconnectNow(e));
	}
	async reconnectNow(e) {
		let t = e.failedOnly ?? !0, n = t ? R(this.failedServers) : [...this.allServers];
		if (M.debug(`Reconnecting MCP servers (failedOnly=${t}) with ${n.length} target(s).`), !t) for (let e of n) this.failedServerSet.has(e) || this.storeFailure(e, F(e));
		try {
			let e = await this.closeServers(n);
			if (!t) {
				let t = new Set(e), r = n.flatMap((e) => {
					if (t.has(e)) return [];
					let n = this.errorsByServer.get(e);
					return n ? [{
						server: e,
						error: n
					}] : [];
				});
				this.failedServers = [], this.failedServerSet = /* @__PURE__ */ new Set(), this.errorsByServer = /* @__PURE__ */ new Map(), this.suppressedAbortFailures = /* @__PURE__ */ new Set();
				for (let { server: e, error: t } of r) this.storeFailure(e, t);
				for (let t of e) this.storeFailure(t, F(t));
			}
			if (this.connectInParallel) await this.connectAllParallel(e);
			else for (let t of e) await this.attemptConnect(t);
		} finally {
			this.refreshActiveServers();
		}
		return this.active;
	}
	async close() {
		await this.enqueueLifecycle(() => this.closeAll());
	}
	enqueueLifecycle(e) {
		let t = this.lifecycleTail.then(e, e);
		return this.lifecycleTail = t.then(() => void 0, () => void 0), t;
	}
	async connectAll() {
		this.failedServers = [], this.failedServerSet = /* @__PURE__ */ new Set(), this.errorsByServer = /* @__PURE__ */ new Map(), this.suppressedAbortFailures = /* @__PURE__ */ new Set();
		let e = [...this.allServers], t = [];
		M.debug(`Connecting ${e.length} MCP server(s).`);
		try {
			if (this.connectInParallel) await this.connectAllParallel(e);
			else for (let n of e) await this.attemptConnect(n), this.failedServerSet.has(n) || t.push(n);
		} catch (n) {
			this.connectInParallel && (t = e.filter((e) => !this.failedServerSet.has(e)));
			let r = R([...t, ...this.failedServers]);
			throw await this.closeServers(r), n;
		}
		return this.refreshActiveServers(), this.active;
	}
	async closeAll() {
		try {
			for (let e of [...this.allServers].reverse()) await this.closeServer(e);
		} finally {
			this.refreshActiveServers();
		}
	}
	async attemptConnect(e) {
		let t = this.strict;
		try {
			M.debug(`Connecting ${N(e)}.`), await this.runConnect(e), this.connectedServerSet.add(e), M.debug(`Connected ${N(e)}.`), this.failedServerSet.has(e) && (this.removeFailedServer(e), this.errorsByServer.delete(e));
		} catch (n) {
			let r = L(n);
			if (Ae(r)) {
				if (this.recordFailure(e, r, "connect"), !this.suppressAbortError) throw this.suppressedAbortFailures.delete(e), r;
				this.suppressedAbortFailures.add(e);
				return;
			}
			if (this.suppressedAbortFailures.delete(e), this.recordFailure(e, r, "connect"), t) throw r;
		}
	}
	refreshActiveServers() {
		M.debug(`Active MCP servers: ${this.active.length}; failed: ${this.failedServers.length}.`);
	}
	recordFailure(e, t, n) {
		C(M, `Failed to ${n} ${N(e)}:`, t), this.storeFailure(e, t);
	}
	storeFailure(e, t) {
		this.failedServerSet.has(e) || (this.failedServers.push(e), this.failedServerSet.add(e)), this.errorsByServer.set(e, t);
	}
	async runConnect(e) {
		this.connectInParallel ? await this.getWorker(e).connect() : (this.serialCloseTasks.delete(e), await ke(() => e.connect(), this.connectTimeoutMs, P("connect", e, this.connectTimeoutMs)));
	}
	async closeServer(e) {
		try {
			return M.debug(`Closing ${N(e)}.`), await this.runClose(e), M.debug(`Closed ${N(e)}.`), !0;
		} catch (t) {
			let n = L(t);
			if (Ae(n)) {
				if (!this.suppressAbortError) throw n;
				return me(M, `Close cancelled for ${N(e)}:`, n), this.errorsByServer.set(e, n), !1;
			}
			return C(M, `Failed to close ${N(e)}:`, n), this.errorsByServer.set(e, n), !1;
		} finally {
			this.connectedServerSet.delete(e);
		}
	}
	async runClose(e) {
		if (this.connectInParallel && this.workers.has(e)) {
			let t = this.workers.get(e);
			if (t) {
				await t.close();
				return;
			}
		}
		let t = this.serialCloseTasks.get(e);
		if (t) try {
			await I(t.task, this.closeTimeoutMs, P("close", e, this.closeTimeoutMs));
			return;
		} catch (n) {
			if (!t.settled) throw n;
			this.serialCloseTasks.get(e) === t && this.serialCloseTasks.delete(e);
		}
		let n = e.close(), r = De(n, (t) => {
			t && this.serialCloseTasks.get(e) === r && this.errorsByServer.set(e, t);
		});
		this.serialCloseTasks.set(e, r), await I(n, this.closeTimeoutMs, P("close", e, this.closeTimeoutMs));
	}
	async closeServers(e) {
		let t = /* @__PURE__ */ new Set();
		for (let n of [...e].reverse()) try {
			await this.closeServer(n) && t.add(n);
		} catch (e) {
			throw this.errorsByServer.set(n, L(e)), e;
		}
		return e.filter((e) => t.has(e));
	}
	async connectAllParallel(e) {
		let t = (await Promise.allSettled(e.map((e) => this.attemptConnect(e)))).find((e) => e.status === "rejected");
		if (t) throw t.reason;
		if (this.strict) {
			let t = e.find((e) => this.failedServerSet.has(e) && !this.suppressedAbortFailures.has(e));
			if (t) throw this.errorsByServer.get(t) || Error(`Failed to connect MCP server '${x(t.name)}'.`);
		}
	}
	getWorker(e) {
		let t = this.workers.get(e);
		if (!t || t.isDone) {
			let t = new Ee(e, this.connectTimeoutMs, this.closeTimeoutMs, (n) => {
				n && this.workers.get(e) === t && this.errorsByServer.set(e, n);
			});
			return this.workers.set(e, t), t;
		}
		return t;
	}
	removeFailedServer(e) {
		this.failedServerSet.has(e) && this.failedServerSet.delete(e), this.suppressedAbortFailures.delete(e), this.failedServers = this.failedServers.filter((t) => t !== e);
	}
});
function De(e, t) {
	let n = {
		task: e,
		settled: !1
	};
	return e.then(() => {
		n.settled = !0, t(null);
	}, (e) => {
		n.settled = !0, t(L(e));
	}), n;
}
function P(e, t, n) {
	if (n === null) return /* @__PURE__ */ Error(`MCP server ${e} timed out.`);
	let r = /* @__PURE__ */ Error(`MCP server ${e} timed out after ${n}ms for '${x(t.name)}'.`);
	return r.name = "TimeoutError", r;
}
function F(e) {
	let t = /* @__PURE__ */ Error(`MCP server '${x(e.name)}' is closed.`);
	return t.name = "ClosedError", t;
}
function Oe(e) {
	let t = /* @__PURE__ */ Error(`MCP server '${x(e.name)}' is closing.`);
	return t.name = "ClosingError", t;
}
async function ke(e, t, n) {
	if (t === null) {
		await e();
		return;
	}
	let r, i = !1, a = e(), o = new Promise((e, a) => {
		r = setTimeout(() => {
			i = !0, a(n);
		}, t);
	});
	try {
		await Promise.race([a, o]);
	} finally {
		r && clearTimeout(r), i && a.catch(() => void 0);
	}
}
async function I(e, t, n) {
	if (t === null) {
		await e;
		return;
	}
	let r, i = !1, a = new Promise((e, a) => {
		r = setTimeout(() => {
			i = !0, a(n);
		}, t);
	});
	try {
		await Promise.race([e, a]);
	} finally {
		r && clearTimeout(r), i && e.catch(() => void 0);
	}
}
function L(e) {
	return e instanceof Error ? e : Error(String(e));
}
function Ae(e) {
	let t = e.code;
	return e.name === "AbortError" || e.name === "CanceledError" || e.name === "CancelledError" || t === "ABORT_ERR" || t === "ERR_ABORTED";
}
function R(e) {
	let t = /* @__PURE__ */ new Set(), n = [];
	for (let r of e) t.has(r) || (t.add(r), n.push(r));
	return n;
}
// ../agents-core/dist/index.mjs
d(_());
// dist/utils.mjs
function je(e) {
	let t = atob(e), n = t.length, r = new Uint8Array(n);
	for (let e = 0; e < n; e++) r[e] = t.charCodeAt(e);
	return r.buffer;
}
function Me(e) {
	let t = new Uint8Array(e), n = 32768, r = "";
	for (let e = 0; e < t.length; e += n) r += String.fromCharCode(...t.subarray(e, e + n));
	return btoa(r);
}
function Ne(e) {
	if (typeof e != "object" || !e || !("type" in e) || typeof e.type != "string" || !e.type || e.type !== "message" || !("content" in e) || !Array.isArray(e.content) || e.content.length < 1) return;
	let t = e.content[e.content.length - 1];
	if (typeof t == "object" && t && "type" in t && typeof t.type == "string") {
		if (t.type === "output_text") return typeof t.text == "string" ? t.text : void 0;
		if (t.type === "output_audio") return typeof t.transcript == "string" ? t.transcript : void 0;
	}
}
function Pe(e) {
	return e.type === "message" && e.role === "assistant" && e.content.some((e) => e.type === "output_audio");
}
function Fe(e, t) {
	let n = e.filter((e) => !t.some((t) => t.itemId === e.itemId)), r = t.filter((t) => !e.some((e) => e.itemId === t.itemId)), i = t.filter((t) => e.some((e) => e.itemId === t.itemId && JSON.stringify(e) !== JSON.stringify(t))), a = [...r, ...i].find(Pe);
	if (a) throw new l(`Assistant output_audio history item ${a.itemId} cannot be replayed through OpenAI Realtime. Convert its transcript to output_text content or remove the item before calling updateHistory().`);
	return {
		removals: n,
		additions: r,
		updates: i
	};
}
function Ie() {
	return typeof window > "u" ? !1 : window.RTCPeerConnection !== void 0;
}
function Le(e) {
	return e.role === "system" ? e : e.role === "assistant" ? {
		...e,
		content: e.content.map((e) => e.type === "output_audio" ? {
			...e,
			audio: null
		} : e)
	} : e.role === "user" ? {
		...e,
		content: e.content.map((e) => e.type === "input_audio" ? {
			...e,
			audio: null
		} : e)
	} : e;
}
function Re(e, t) {
	if (e.role !== "assistant" || t.role !== "assistant") return t;
	let n = t.content.map((t, n) => {
		if (t.type !== "output_audio" || typeof t.transcript == "string" && t.transcript.length !== 0) return t;
		let r = e.content[n];
		return r && r.type === "output_audio" && typeof r.transcript == "string" && r.transcript.length > 0 ? {
			...t,
			transcript: r.transcript
		} : t;
	});
	return {
		...t,
		content: n
	};
}
function ze(e, t, n) {
	if (t.type === "conversation.item.input_audio_transcription.completed") return e.map((e) => {
		if (e.itemId === t.item_id && e.type === "message" && "role" in e && e.role === "user") {
			let n = e.content.map((e) => e.type === "input_audio" ? {
				...e,
				transcript: t.transcript
			} : e);
			return {
				...e,
				content: n,
				status: "completed"
			};
		}
		return e;
	});
	let r = !n && t.type === "message" ? Le(t) : t, i = e.findIndex((e) => e.itemId === t.itemId);
	if (i !== -1) {
		let t = e[i], a = r.type === "message" && t.type === "message" ? Re(t, r) : r;
		return e.map((e, t) => t === i ? a : !n && e.type === "message" ? Le(e) : e);
	}
	if (t.previousItemId === null) return [r, ...e];
	if (t.previousItemId) {
		let n = e.findIndex((e) => e.itemId === t.previousItemId);
		return n === -1 ? [...e, r] : [
			...e.slice(0, n + 1),
			r,
			...e.slice(n + 1)
		];
	}
	return [...e, r];
}
var Be = {
	"User-Agent": `Agents/JavaScript ${j.version}`,
	"X-OpenAI-Agents-SDK": `openai-agents-sdk.${j.version}`
}, Ve = `openai-agents-sdk.${j.version}`;
function He(e, t) {
	let { name: n, arguments: r, ...i } = t;
	return new o({
		type: "hosted_tool_call",
		name: n,
		arguments: JSON.stringify(r),
		status: "in_progress",
		providerData: { ...i }
	}, e);
}
function Ue(e) {
	if (e.rawItem.type !== "function_call" && e.rawItem.type !== "hosted_tool_call") throw Error("Invalid approval item type for Realtime MCP approval request");
	let { name: t, arguments: n, providerData: r } = e.rawItem, { itemId: i, serverLabel: a, ...o } = r ?? {};
	if (!i || !a) throw Error("Invalid approval item for Realtime MCP approval request");
	return {
		type: "mcp_approval_request",
		itemId: i,
		serverLabel: a,
		...o,
		name: t,
		arguments: n ? JSON.parse(n) : {},
		approved: null
	};
}
// dist/realtimeAgent.mjs
var z = class extends e {
	voice;
	constructor(e) {
		super(e), this.voice = e.voice;
	}
};
Function.prototype.toString.call(Object);
// dist/clientMessages.mjs
function B(e, t) {
	let n = t;
	return e in n && n[e] !== void 0;
}
function We(e) {
	return B("modalities", e) || B("inputAudioFormat", e) || B("outputAudioFormat", e) || B("inputAudioTranscription", e) || B("turnDetection", e) || B("inputAudioNoiseReduction", e) || B("speed", e);
}
function Ge(e) {
	if (!We(e)) {
		let t = e.audio?.input ?? void 0, n = e.audio?.output ?? void 0, r = t ? {
			format: V(t?.format),
			noiseReduction: t?.noiseReduction ?? null,
			transcription: t?.transcription,
			turnDetection: t?.turnDetection
		} : void 0, i = n?.voice ?? e.voice, a = n || i !== void 0 ? {
			format: V(n?.format),
			voice: i,
			speed: n?.speed
		} : void 0;
		return {
			model: e.model,
			instructions: e.instructions,
			toolChoice: e.toolChoice,
			tools: e.tools,
			parallelToolCalls: e.parallelToolCalls,
			reasoning: e.reasoning,
			tracing: e.tracing,
			providerData: e.providerData,
			prompt: e.prompt,
			outputModalities: e.outputModalities,
			audio: r || a ? {
				input: r,
				output: a
			} : void 0
		};
	}
	return {
		model: e.model,
		instructions: e.instructions,
		toolChoice: e.toolChoice,
		tools: e.tools,
		parallelToolCalls: e.parallelToolCalls,
		reasoning: e.reasoning,
		tracing: e.tracing,
		providerData: e.providerData,
		prompt: e.prompt,
		outputModalities: e.modalities,
		audio: {
			input: {
				format: V(e.inputAudioFormat),
				noiseReduction: e.inputAudioNoiseReduction ?? null,
				transcription: e.inputAudioTranscription,
				turnDetection: e.turnDetection
			},
			output: {
				format: V(e.outputAudioFormat),
				voice: e.voice,
				speed: e.speed
			}
		}
	};
}
function V(e) {
	if (!e) return;
	if (typeof e == "object") return e.type === "audio/pcm" && typeof e.rate == "number" && !Number.isFinite(e.rate) ? {
		type: "audio/pcm",
		rate: 24e3
	} : e;
	let t = String(e);
	return t === "pcm16" ? {
		type: "audio/pcm",
		rate: 24e3
	} : t === "g711_ulaw" ? { type: "audio/pcmu" } : t === "g711_alaw" ? { type: "audio/pcma" } : {
		type: "audio/pcm",
		rate: 24e3
	};
}
// dist/guardrail.mjs
function Ke(e) {
	return { debounceTextLength: e.debounceTextLength ?? 100 };
}
function qe({ policyHint: e, ...t }) {
	let n = v(t), r = e ?? n.name;
	return {
		...n,
		policyHint: r,
		run: async (e) => {
			let t = await n.run(e);
			return {
				...t,
				guardrail: {
					...t.guardrail,
					policyHint: r
				}
			};
		}
	};
}
function H(e) {
	let t = e ?? {};
	try {
		return JSON.stringify(t) ?? "{}";
	} catch {
		return O(t);
	}
}
function Je(e) {
	return `
⚠️ Your last answer was blocked. 
Failed Guardrail Reason: ${e.guardrail.policyHint}. 
Failure Details: ${H(e.output.outputInfo)}. 
Please respond again following policy. Apologize for not being able to answer the question (while avoiding the specific reason) and divert discussion back to an approved topic immediately and not invite more discussion.
`.trim();
}
T({ itemId: D() });
var Ye = y("role", [
	T({
		itemId: D(),
		previousItemId: D().nullable().optional(),
		type: S("message"),
		role: S("system"),
		content: p(T({
			type: S("input_text"),
			text: D()
		}))
	}),
	T({
		itemId: D(),
		previousItemId: D().nullable().optional(),
		type: S("message"),
		role: S("user"),
		status: u([
			"in_progress",
			"completed",
			"incomplete"
		]),
		content: p(T({
			type: S("input_text"),
			text: D()
		}).or(T({
			type: S("input_audio"),
			audio: D().nullable().optional(),
			transcript: D().nullable()
		})).or(T({
			type: S("input_image"),
			image_url: D().optional(),
			detail: D().optional()
		}).passthrough()))
	}),
	T({
		itemId: D(),
		previousItemId: D().nullable().optional(),
		type: S("message"),
		role: S("assistant"),
		status: u([
			"in_progress",
			"completed",
			"incomplete"
		]),
		content: p(T({
			type: S("output_text"),
			text: D()
		}).or(T({
			type: S("output_audio"),
			audio: D().nullable().optional(),
			transcript: D().nullable().optional()
		})))
	})
]), Xe = T({
	itemId: D(),
	previousItemId: D().nullable().optional(),
	type: S("function_call"),
	status: u([
		"in_progress",
		"completed",
		"incomplete"
	]),
	arguments: D(),
	name: D(),
	output: D().nullable()
}), Ze = T({
	itemId: D(),
	previousItemId: D().nullable().optional(),
	type: u(["mcp_call", "mcp_tool_call"]),
	status: u([
		"in_progress",
		"completed",
		"incomplete"
	]),
	arguments: D(),
	name: D(),
	output: D().nullable()
}), Qe = T({
	itemId: D(),
	type: S("mcp_approval_request"),
	serverLabel: D(),
	name: D(),
	arguments: _e(D(), f()),
	approved: h().optional().nullable()
}), U = ne("openai-agents:realtime"), $e = T({ type: D() }).passthrough(), W = T({ item: T({}).passthrough() }).passthrough(), et = T({ response: T({}).passthrough() }).passthrough(), tt = T({ session: T({}).passthrough() }).passthrough(), G = T({ item_id: D() }).passthrough(), K = T({
	delta: D(),
	item_id: D(),
	response_id: D()
}).passthrough(), nt = {
	"conversation.item.added": W,
	"conversation.item.done": W,
	"conversation.item.retrieved": W,
	"response.output_item.added": W.extend({ response_id: D() }),
	"response.output_item.done": W.extend({ response_id: D() }),
	"response.created": et,
	"response.done": et,
	"session.created": tt,
	"session.updated": tt,
	"conversation.item.deleted": G,
	"conversation.item.truncated": G,
	"conversation.item.input_audio_transcription.completed": G,
	"response.mcp_call.in_progress": G,
	"mcp_list_tools.in_progress": T({ item_id: D().optional() }).passthrough(),
	"response.output_text.delta": K,
	"response.output_audio_transcript.delta": K,
	"response.output_audio.delta": K.extend({ content_index: w() })
}, rt = T({ response: T({
	id: D().nullish(),
	output: p(f()).nullish(),
	usage: T({
		input_tokens: w().optional(),
		output_tokens: w().optional(),
		input_token_details: s.nullish(),
		output_token_details: s.nullish()
	}).nullish()
}).passthrough() }).passthrough();
function q(e) {
	let t;
	try {
		t = JSON.parse(e.data.toString());
	} catch {
		return {
			data: null,
			raw: null
		};
	}
	let n = $e.safeParse(t);
	if (!n.success) return {
		data: null,
		raw: null
	};
	let r = n.data, i = Object.prototype.hasOwnProperty.call(nt, r.type) ? nt[r.type] : void 0;
	return {
		data: i && !i.safeParse(r).success ? null : r,
		raw: r
	};
}
// dist/openaiRealtimeBase.mjs
var it = "gpt-realtime-2.1", J = {
	outputModalities: ["audio"],
	audio: {
		input: {
			format: {
				type: "audio/pcm",
				rate: 24e3
			},
			transcription: { model: "gpt-live-transcribe" },
			turnDetection: { type: "semantic_vad" },
			noiseReduction: null
		},
		output: {
			format: {
				type: "audio/pcm",
				rate: 24e3
			},
			speed: 1
		}
	}
};
function at(e, t) {
	return Array.isArray(t) ? t.map((t) => t && typeof t == "object" && "type" in t && e === "assistant" && t.type === "audio" ? {
		...t,
		type: "output_audio"
	} : e === "user" && t && typeof t == "object" && t.type === "input_audio" ? {
		...t,
		transcript: t.transcript ?? null
	} : t) : t;
}
function ot(e) {
	return typeof globalThis.structuredClone == "function" ? globalThis.structuredClone(e) : JSON.parse(JSON.stringify(e));
}
var st = "root", Y = class e extends n {
	#e;
	#t;
	#n = null;
	#r = null;
	#i = /* @__PURE__ */ new Map();
	#a = 0;
	eventEmitter = new t();
	constructor(e = {}) {
		super(), this.#e = e.model ?? "gpt-realtime-2.1", this.#t = e.apiKey;
	}
	get currentModel() {
		return this.#e;
	}
	set currentModel(e) {
		this.#e = e;
	}
	_afterAudioDoneEvent() {}
	get _rawSessionConfig() {
		return this.#r ?? null;
	}
	async _getApiKey(e) {
		let t = e.apiKey ?? this.#t;
		return typeof t == "function" ? await t() : t;
	}
	_onMessage(e) {
		let { data: t, raw: n } = q(e);
		if (n !== null && (this.emit("*", ot(n)), t !== null)) {
			if (t.type === "conversation.item.added" && t.item.id && this.#o(t.item.id, "create"), t.type === "error") {
				let e = t.error?.event_id;
				typeof e == "string" && this.#i.delete(e), this.emit("error", {
					type: "error",
					error: t
				});
			} else t.type.includes(".") && this.emit(t.type, t);
			if (t.type === "response.created") this.emit("turn_started", {
				type: "response_started",
				providerData: { ...t }
			});
			else if (t.type === "session.updated" && (this.#r = t.session), t.type === "response.done") {
				let e = rt.safeParse(t);
				if (!e.success) {
					pe(U, "Error parsing response done event", e.error);
					return;
				}
				let n = e.data.response.usage?.input_tokens ?? 0, r = e.data.response.usage?.output_tokens ?? 0, i = n + r, a = new c({
					inputTokens: n,
					inputTokensDetails: e.data.response.usage?.input_token_details ?? {},
					outputTokens: r,
					outputTokensDetails: e.data.response.usage?.output_token_details ?? {},
					totalTokens: i
				});
				this.emit("usage_update", a), this.emit("turn_done", {
					type: "response_done",
					response: {
						id: e.data.response.id ?? "",
						output: e.data.response.output ?? [],
						usage: {
							inputTokens: n,
							inputTokensDetails: e.data.response.usage?.input_token_details ?? {},
							outputTokens: r,
							outputTokensDetails: e.data.response.usage?.output_token_details ?? {},
							totalTokens: i
						}
					}
				});
			} else if (t.type === "response.output_audio.done") this.emit("audio_done"), this._afterAudioDoneEvent();
			else if (t.type === "conversation.item.deleted") this.#o(t.item_id, "delete"), this.emit("item_deleted", { itemId: t.item_id });
			else if (t.type === "conversation.item.input_audio_transcription.completed" || t.type === "conversation.item.truncated") this.sendEvent({
				type: "conversation.item.retrieve",
				item_id: t.item_id
			});
			else if (t.type === "conversation.item.input_audio_transcription.delta" || t.type === "response.output_text.delta" || t.type === "response.output_audio_transcript.delta" || t.type === "response.function_call_arguments.delta") t.type === "response.output_audio_transcript.delta" ? this.emit("audio_transcript_delta", {
				type: "transcript_delta",
				delta: t.delta,
				itemId: t.item_id,
				responseId: t.response_id
			}) : t.type === "response.output_text.delta" && this.emit("output_text_delta", {
				type: "output_text_delta",
				delta: t.delta,
				itemId: t.item_id,
				responseId: t.response_id
			});
			else {
				if (t.type === "conversation.item.added" || t.type === "conversation.item.done" || t.type === "conversation.item.retrieved") {
					if (t.item.type === "mcp_list_tools" && t.type === "conversation.item.done") {
						let e = t.item.server_label ?? "", n = t.item.tools ?? [];
						if (typeof e != "string" || !Array.isArray(n) || n.some((e) => !e || typeof e.name != "string")) return;
						try {
							this.emit("mcp_tools_listed", {
								serverLabel: e,
								tools: n
							});
						} catch (e) {
							C(U, "Error emitting mcp_tools_listed", e, t.item);
						}
						return;
					}
					if (t.item.type === "message") {
						let e = t.type === "conversation.item.added" || t.type === "conversation.item.done" ? t.previous_item_id : void 0, n = Ye.safeParse({
							itemId: t.item.id,
							previousItemId: e,
							type: t.item.type,
							role: t.item.role,
							content: at(t.item.role, t.item.content),
							status: t.item.status ?? (t.type === "conversation.item.added" ? "in_progress" : "completed")
						});
						n.success && this.emit("item_update", n.data);
						return;
					}
					if (t.item.type === "mcp_approval_request" && t.type === "conversation.item.done") {
						let e = t.item;
						if (e.arguments !== void 0 && typeof e.arguments != "string") return;
						let n;
						try {
							n = JSON.parse(e.arguments || "{}");
						} catch {
							let t = "Invalid MCP approval arguments.";
							typeof e.id == "string" && this.sendEvent({
								type: "conversation.item.create",
								previous_item_id: e.id,
								item: {
									type: "mcp_approval_response",
									approval_request_id: e.id,
									approve: !1,
									reason: t
								}
							}), U.warn(t);
							return;
						}
						let r = Qe.safeParse({
							itemId: e.id,
							type: e.type,
							serverLabel: e.server_label,
							name: e.name,
							arguments: n,
							approved: e.approved
						});
						r.success && (this.emit("item_update", r.data), this.emit("mcp_approval_request", r.data));
						return;
					}
					if (t.item.type === "mcp_tool_call" || t.item.type === "mcp_call") {
						let e = t.type === "conversation.item.done" ? "completed" : "in_progress", n = Ze.safeParse({
							itemId: t.item.id,
							type: t.item.type,
							status: e,
							arguments: t.item.arguments,
							name: t.item.name,
							output: t.item.output ?? null
						});
						if (!n.success) return;
						this.emit("item_update", n.data), t.type === "conversation.item.done" && this.emit("mcp_tool_call_completed", n.data);
						return;
					}
				}
				if (t.type === "response.mcp_call.in_progress") {
					let e = t;
					this.sendEvent({
						type: "conversation.item.retrieve",
						item_id: e.item_id
					});
				} else if (t.type === "mcp_list_tools.in_progress") {
					let e = t;
					e.item_id && this.sendEvent({
						type: "conversation.item.retrieve",
						item_id: e.item_id
					});
				} else if (t.type === "response.output_item.done" || t.type === "response.output_item.added") {
					let e = t.item;
					if (e.type === "function_call" && e.status === "completed") {
						let n = Xe.safeParse({
							itemId: e.id,
							type: e.type,
							status: "in_progress",
							arguments: e.arguments,
							name: e.name,
							output: null
						});
						if (!n.success || e.call_id !== void 0 && typeof e.call_id != "string") return;
						this.emit("item_update", n.data), this.emit("function_call", {
							id: e.id,
							type: "function_call",
							callId: e.call_id ?? "",
							arguments: e.arguments ?? "",
							name: e.name ?? "",
							responseId: t.response_id
						});
						return;
					}
					if (e.type === "mcp_tool_call" || e.type === "mcp_call") {
						let n = Ze.safeParse({
							itemId: e.id,
							type: e.type,
							status: t.type === "response.output_item.done" ? "completed" : "in_progress",
							arguments: e.arguments,
							name: e.name,
							output: e.output ?? null
						});
						if (!n.success) return;
						this.emit("item_update", n.data);
						return;
					}
					if (e.type === "message") {
						let n = Ye.safeParse({
							itemId: e.id,
							type: e.type,
							role: e.role,
							content: at(e.role, e.content),
							status: t.type === "response.output_item.done" ? e.status ?? "completed" : e.status ?? "in_progress"
						});
						n.success && this.emit("item_update", n.data);
						return;
					}
				}
			}
		}
	}
	_onError(e) {
		this.emit("error", {
			type: "error",
			error: e
		});
	}
	_onOpen() {
		this.emit("connected");
	}
	#o(e, t) {
		for (let [n, r] of this.#i) if (r.itemId === e && r.kind === t) {
			this.#i.delete(n);
			return;
		}
	}
	#s(e, t, n) {
		let r = `agents_${t}_${++this.#a}`;
		this.#i.set(r, {
			itemId: e,
			kind: t
		});
		try {
			this.sendEvent({
				...n,
				event_id: r
			});
		} catch (e) {
			throw this.#i.delete(r), e;
		}
	}
	_onClose() {
		this.#i.clear(), this.emit("disconnected");
	}
	requestResponse(e) {
		this.sendEvent({
			type: "response.create",
			...e ? { response: e } : {}
		});
	}
	sendMessage(e, t, { triggerResponse: n = !0 } = {}) {
		let r = typeof e == "string" ? [{
			type: "input_text",
			text: e
		}] : e.content.map((e) => e.type === "input_image" ? {
			type: "input_image",
			image_url: e.image,
			...e.providerData ?? {}
		} : e);
		this.sendEvent({
			type: "conversation.item.create",
			item: {
				type: "message",
				role: "user",
				content: r
			},
			...t
		}), n && this.requestResponse();
	}
	addImage(e, { triggerResponse: t = !0 } = {}) {
		this.sendMessage({
			type: "message",
			role: "user",
			content: [{
				type: "input_image",
				image: e
			}]
		}, {}, { triggerResponse: t });
	}
	_getMergedSessionConfig(t) {
		let n = Ge(t), r = n.audio?.input?.noiseReduction, i = n.audio?.input?.transcription, a = e.buildTurnDetectionConfig(n.audio?.input?.turnDetection), o = {
			type: "realtime",
			instructions: n.instructions,
			model: n.model ?? this.#e,
			output_modalities: n.outputModalities ?? J.outputModalities,
			audio: {
				input: {
					format: n.audio?.input?.format ?? J.audio?.input?.format,
					noise_reduction: r === void 0 ? J.audio?.input?.noiseReduction : r,
					transcription: i === void 0 ? J.audio?.input?.transcription : i,
					turn_detection: a === void 0 ? J.audio?.input?.turnDetection : a
				},
				output: {
					format: n.audio?.output?.format ?? J.audio?.output?.format,
					voice: n.audio?.output?.voice ?? J.audio?.output?.voice,
					speed: n.audio?.output?.speed ?? J.audio?.output?.speed
				}
			},
			tool_choice: n.toolChoice ?? J.toolChoice,
			...n.parallelToolCalls === void 0 ? {} : { parallel_tool_calls: n.parallelToolCalls },
			...n.reasoning ? { reasoning: n.reasoning } : {},
			...n.providerData ?? {}
		};
		return n.prompt && (o.prompt = {
			id: n.prompt.promptId,
			version: n.prompt.version,
			variables: n.prompt.variables
		}), n.tools && n.tools.length > 0 && (o.tools = n.tools.map((e) => {
			let t = (e) => Object.fromEntries(Object.entries(e).filter(([, e]) => e !== void 0));
			return e.type === "mcp" ? t({
				type: "mcp",
				server_label: e.server_label,
				server_url: e.server_url,
				server_description: e.server_description,
				connector_id: e.connector_id,
				authorization: e.authorization,
				headers: e.headers,
				allowed_tools: e.allowed_tools,
				require_approval: e.require_approval === void 0 ? void 0 : he(e.require_approval)
			}) : t({
				type: e.type,
				name: e.name,
				description: e.description,
				parameters: e.parameters
			});
		})), o;
	}
	buildSessionPayload(e) {
		return this._getMergedSessionConfig(e);
	}
	static buildTurnDetectionConfig(e) {
		if (e === void 0) return;
		if (e === null) return null;
		let { type: t, createResponse: n, create_response: r, eagerness: i, interruptResponse: a, interrupt_response: o, prefixPaddingMs: s, prefix_padding_ms: c, silenceDurationMs: l, silence_duration_ms: u, threshold: d, idleTimeoutMs: f, idle_timeout_ms: p, modelVersion: m, model_version: h, ...g } = e, _ = {
			type: t,
			create_response: n ?? r,
			eagerness: i,
			interrupt_response: a ?? o,
			prefix_padding_ms: s ?? c,
			silence_duration_ms: l ?? u,
			idle_timeout_ms: f ?? p,
			model_version: m ?? h,
			threshold: d,
			...g
		};
		return Object.keys(_).forEach((e) => {
			_[e] === void 0 && delete _[e];
		}), Object.keys(_).length > 0 ? _ : void 0;
	}
	set _tracingConfig(e) {
		this.#n = e;
	}
	_updateTracingConfig(e) {
		this.#n === void 0 && (this.#n = null), e === "auto" ? this.sendEvent({
			type: "session.update",
			session: {
				type: "realtime",
				tracing: "auto"
			}
		}) : this.#n !== null && typeof this.#n != "string" && typeof e != "string" ? U.warn("Tracing config is already set, skipping setting it again. This likely happens when you already set a tracing config on session creation.") : e === null ? (U.debug("Disabling tracing for this session. It cannot be turned on for this session from this point on."), this.sendEvent({
			type: "session.update",
			session: {
				type: "realtime",
				tracing: null
			}
		})) : this.#n === null || typeof this.#n == "string" ? this.sendEvent({
			type: "session.update",
			session: {
				type: "realtime",
				tracing: e
			}
		}) : e?.group_id !== this.#n?.group_id || e?.metadata !== this.#n?.metadata || e?.workflow_name !== this.#n?.workflow_name ? U.warn("Mismatch in tracing config. Ignoring the new tracing config. This likely happens when you already set a tracing config on session creation. Current tracing config: %s, new tracing config: %s", JSON.stringify(this.#n), JSON.stringify(e)) : this.sendEvent({
			type: "session.update",
			session: {
				type: "realtime",
				tracing: e
			}
		});
	}
	updateSessionConfig(e) {
		let t = this.buildSessionPayload(e);
		this.sendEvent({
			type: "session.update",
			session: t
		});
	}
	sendFunctionCallOutput(e, t, n = !0) {
		this.sendEvent({
			type: "conversation.item.create",
			item: {
				type: "function_call_output",
				output: t,
				call_id: e.callId
			}
		});
		try {
			let n = Xe.parse({
				itemId: e.id,
				previousItemId: e.previousItemId,
				type: "function_call",
				status: "completed",
				arguments: e.arguments,
				name: e.name,
				output: t
			});
			this.emit("item_update", n);
		} catch (t) {
			C(U, "Error parsing tool call item", t, e);
		}
		n && this.requestResponse();
	}
	sendAudio(e, { commit: t = !1 } = {}) {
		this.sendEvent({
			type: "input_audio_buffer.append",
			audio: Me(e)
		}), t && this.sendEvent({ type: "input_audio_buffer.commit" });
	}
	resetHistory(e, t) {
		let { removals: n, additions: r, updates: i } = Fe(e, t), a = (e) => e.type === "mcp_call" || e.type === "mcp_tool_call" || e.type === "mcp_approval_request", o = new Set(e.filter(a).map((e) => e.itemId)), s = [...r, ...i].find((e) => a(e) || o.has(e.itemId));
		if (s) {
			let t = e.find((e) => e.itemId === s.itemId), n = t && a(t) ? `itemId ${s.itemId} replaces an existing '${t.type}' item with a '${s.type}' item` : `a '${s.type}' item (itemId: ${s.itemId}) would be added or updated`;
			throw new l(`MCP items cannot be added or updated via updateHistory(). Found ${n}. Leave existing MCP items unchanged, or remove them from history entirely, before calling updateHistory().`);
		}
		let c = i.find((e) => e.type === "function_call");
		if (c) throw new l(`updateHistory() cannot replace item ${c.itemId} with a function_call. Leave the original item unchanged, remove it, or replace it with a message.`);
		let u = new Set(n.map((e) => e.itemId));
		for (let e of i) u.add(e.itemId);
		if (u.size > 0) for (let e of u) this.#s(e, "delete", {
			type: "conversation.item.delete",
			item_id: e
		});
		let d = new Set([...r, ...i].map((e) => e.itemId)), f = /* @__PURE__ */ new Map();
		for (let e of this.#i.values()) f.set(e.itemId, e.kind === "create");
		let p = (e) => !d.has(e.itemId) && f.get(e.itemId) !== !1, m = -1;
		for (let [e, n] of t.entries()) p(n) && (m = e);
		let h = st;
		for (let [e, n] of t.entries()) if (!d.has(n.itemId)) p(n) && (h = n.itemId);
		else if (n.type === "message") {
			let t = {
				type: "message",
				role: n.role,
				content: n.content,
				id: n.itemId
			};
			n.role !== "system" && n.status && (t.status = n.status), this.#s(n.itemId, "create", {
				type: "conversation.item.create",
				...e < m ? { previous_item_id: h } : {},
				item: t
			}), h = n.itemId;
		} else n.type === "function_call" && U.warn("Function calls cannot be manually added or updated at the moment. Ignoring.");
	}
	sendMcpResponse(e, t, n) {
		this.sendEvent({
			type: "conversation.item.create",
			previous_item_id: e.itemId,
			item: {
				type: "mcp_approval_response",
				approval_request_id: e.itemId,
				approve: t,
				...n === void 0 ? {} : { reason: n }
			}
		});
	}
}, ct = class {
	sendEventNow;
	onError;
	#e = !1;
	#t = "free";
	#n = 0;
	#r = 0;
	#i = /* @__PURE__ */ new Set();
	#a = /* @__PURE__ */ new Set();
	#o = null;
	#s = /* @__PURE__ */ new Set();
	#c = 0;
	constructor(e, t) {
		this.sendEventNow = e, this.onError = t;
	}
	get ongoingResponse() {
		return this.#e;
	}
	get responseControl() {
		return this.#t;
	}
	get pendingResponseCreateEventId() {
		return this.#o?.eventId ?? null;
	}
	requestResponseCreate(e, { manual: t = !1 } = {}) {
		let n = this.#l(t), r = this.#c, i = this.#p({
			event: e,
			manual: t,
			requestVersion: n
		});
		i ? this.#d(i, r) : this.#u({
			event: e,
			manual: t,
			requestVersion: n,
			generation: r
		});
	}
	markResponseCreated() {
		this.#e = !0, this.#h(), this.#t = "free", this.#x();
	}
	markResponseDone() {
		this.#e = !1, this.#h(), this.#t = "free", this.#x();
	}
	releaseWaiters() {
		this.#c += 1, this.#e = !1, this.#i.clear(), this.#a.clear(), this.#o = null, this.#t = "free", this.#x();
	}
	beginCancelResponse() {
		return !this.#e || this.#t === "cancel_requested" ? !1 : (this.#t = "cancel_requested", this.#x(), !0);
	}
	handleResponseCreateError(e) {
		let t = e.error, n = typeof t?.event_id == "string" ? t.event_id : void 0;
		return n ? this.#m(n) : this.#b(t) ? this.#m() : !1;
	}
	#l(e) {
		this.#n += 1;
		let t = this.#n;
		return this.#i.add(t), e && this.#a.add(t), this.#x(), t;
	}
	async #u({ event: e, manual: t, requestVersion: n, generation: r }) {
		let i = await this.#f({
			event: e,
			manual: t,
			requestVersion: n,
			generation: r
		});
		i && r === this.#c && this.#d(i, r);
	}
	#d(e, t) {
		if (t === this.#c) try {
			this.sendEventNow(e.event);
		} catch (t) {
			this.#m(e.eventId), this.onError?.(t);
			return;
		}
	}
	async #f({ event: e, manual: t, requestVersion: n, generation: r }) {
		for (; r === this.#c && this.#i.has(n);) {
			let i = this.#p({
				event: e,
				manual: t,
				requestVersion: n
			});
			if (i) return i;
			await this.#S(r);
		}
		return null;
	}
	#p({ event: e, manual: t, requestVersion: n }) {
		if (!this.#i.has(n) || this.#e || this.#t !== "free" || this.#_() !== n) return null;
		this.#t = "create_requested";
		let r = typeof e.event_id == "string" ? e.event_id : this.#y(), i = t ? n : this.#v(n), a = {
			event: {
				...e,
				event_id: r
			},
			eventId: r,
			requestVersion: n,
			targetVersion: i,
			manual: t
		};
		return this.#o = a, a;
	}
	#m(e) {
		return this.#t !== "create_requested" || this.#o === null || e && this.#o.eventId !== e ? !1 : (this.#g(this.#o), this.#i.delete(this.#o.requestVersion), this.#o.manual && this.#a.delete(this.#o.requestVersion), this.#o = null, this.#t = "free", this.#x(), !0);
	}
	#h() {
		if (this.#o !== null) {
			for (let e = this.#o.requestVersion; e <= this.#o.targetVersion; e += 1) this.#i.delete(e), this.#a.delete(e);
			this.#o = null;
		}
	}
	#g(e) {
		for (let t = e.requestVersion + 1; t <= e.targetVersion; t += 1) this.#i.add(t);
	}
	#_() {
		return this.#i.size === 0 ? null : Math.min(...this.#i);
	}
	#v(e) {
		let t = Math.min(...Array.from(this.#a).filter((t) => t >= e)), n = Number.isFinite(t) ? Array.from(this.#i).filter((e) => e < t) : Array.from(this.#i);
		return Math.max(...n);
	}
	#y() {
		return this.#r += 1, `agents_js_response_create_${this.#r}`;
	}
	#b(e) {
		return (typeof e?.code == "string" ? e.code : "").includes("response_create") ? !0 : (typeof e?.message == "string" ? e.message : "").includes("response.create");
	}
	#x() {
		let e = Array.from(this.#s);
		this.#s.clear();
		for (let t of e) t();
	}
	#S(e) {
		return e === this.#c ? new Promise((e) => {
			this.#s.add(e);
		}) : Promise.resolve();
	}
}, lt = 5e3, ut = class extends Y {
	options;
	#e;
	#t = {
		status: "disconnected",
		peerConnection: void 0,
		dataChannel: void 0,
		callId: void 0
	};
	#n;
	#r = !1;
	#i = !1;
	#a = [];
	#o;
	#s;
	#c;
	#l;
	#u = 0;
	#d;
	#f = new ct((e) => this.#g(e), (e) => this._onError(e));
	#p(e) {
		try {
			this._onError(e);
		} catch {}
	}
	#m(e, t = !0) {
		let n = !1, r;
		try {
			this.close();
		} catch (e) {
			n = !0, r = e;
		}
		t && this.#p(e), n && this.#p(r);
	}
	constructor(e = {}) {
		if (typeof RTCPeerConnection > "u") throw Error("WebRTC is not supported in this environment");
		super(e), this.options = e, this.#e = e.baseUrl ?? "https://api.openai.com/v1/realtime/calls", this.#n = e.useInsecureApiKey ?? !1;
	}
	get callId() {
		return this.#t.callId;
	}
	get status() {
		return this.#t.status;
	}
	get connectionState() {
		return this.#t;
	}
	get muted() {
		return this.#i;
	}
	async connect(e) {
		if (this.#t.status === "connected") return;
		if (this.#c) return this.#c;
		if (this.#t.status === "connecting") {
			U.warn("Realtime connection already in progress but no promise found");
			return;
		}
		let t = this.currentModel, n = e.model ?? t;
		this.currentModel = n;
		let r = e.url ?? this.#e, i = ++this.#u, a, o, s = new Promise((e, t) => {
			a = e, o = t;
		}), c = !0, u = () => this.#u === i, d = () => u() ? (c && (this.currentModel = t), this.#c = void 0, this.#l = void 0, this.#u += 1, !0) : !1, f = async () => {
			let t;
			try {
				t = await this._getApiKey(e);
			} catch (e) {
				d(), o(e);
				return;
			}
			if (!u()) return;
			let n = typeof t == "string" && t.startsWith("ek_");
			if (ue() && !this.#n && !n) d(), o(new l("Using the WebRTC connection in a browser environment requires an ephemeral client key. If you need to use a regular API key, use the WebSocket transport or set the `useInsecureApiKey` option to true."));
			else try {
				let n = {
					...e.initialSessionConfig || {},
					model: this.currentModel
				}, s = new URL(r), l = new RTCPeerConnection(), f = l.createDataChannel("oai-events"), p, m = (e) => {
					e.onconnectionstatechange = () => {
						this.#_(e);
					};
				};
				if (m(l), this.#t = {
					status: "connecting",
					peerConnection: l,
					dataChannel: f,
					callId: p
				}, this.emit("connection_change", this.#t.status), this.#u !== i || this.#t.dataChannel !== f) throw Error("Connection closed before setup completed");
				let h = (e) => {
					let t, r = () => {
						if (this.#u !== i || this.#t.dataChannel !== e) return;
						this.#t = {
							status: "connecting",
							peerConnection: l,
							dataChannel: e,
							callId: p
						};
						let r = !1, s, f = () => {
							s !== void 0 && clearTimeout(s), e.removeEventListener("message", _), e.removeEventListener("close", v);
						}, m = (t, n = !0, i = !0) => {
							if (r) return;
							r = !0, f(), o(t);
							let a = d();
							n && a && this.#t.dataChannel === e ? this.#m(t, i) : n && i && this.#p(t);
						};
						this.#l = () => {
							m(/* @__PURE__ */ Error("Connection closed before session config was acknowledged"), !1);
						};
						let h = () => this.#u === i && this.#t.status === "connected" && this.#t.dataChannel === e && e.readyState === "open", g = () => {
							if (!r) {
								if (f(), this.#t.status !== "connecting" || this.#t.dataChannel !== e || e.readyState !== "open") m(/* @__PURE__ */ Error("Connection closed before session config was acknowledged"));
								else {
									this.#t = {
										status: "connected",
										peerConnection: l,
										dataChannel: e,
										callId: p
									}, this.#u === i && (this.#c = void 0);
									try {
										if (this.emit("connection_change", this.#t.status), !h() || (this._onOpen(), !h())) {
											m(/* @__PURE__ */ Error("Connection closed before session config was acknowledged"));
											return;
										}
									} catch (e) {
										m(e);
										return;
									}
									c = !1, u() && (this.#l = void 0), r = !0, a();
								}
							}
						}, _ = (e) => {
							let { data: t } = q(e);
							t?.type === "session.updated" && g();
						}, v = () => {
							g();
						};
						s = setTimeout(() => {
							r || (U.warn("Timed out waiting for session.updated ack — resolving connect() anyway"), g());
						}, 5e3), e.addEventListener("message", _), e.addEventListener("close", v);
						let y = (t) => {
							if (this.#u !== i || this.#t.dataChannel !== e) return;
							let { data: a } = q(t);
							if (a?.type === "error" && !r) m(a, !0, !1), this._onMessage(t);
							else if (this._onMessage(t), this.#u === i && this.#t.dataChannel === e && a && (a.type === "error" && this.#f.handleResponseCreateError(a), a.type === "response.created" ? (this.#r = !0, this.#f.markResponseCreated()) : a.type === "response.done" && (this.#r = !1, this.#f.markResponseDone()), a.type === "session.created")) {
								this._tracingConfig = "tracing" in a.session ? a.session.tracing ?? null : null;
								let e = n.tracing === void 0 ? "auto" : n.tracing;
								this._updateTracingConfig(e);
							}
						};
						e.addEventListener("message", y), t = () => {
							f(), e.removeEventListener("message", y);
						};
						try {
							this.updateSessionConfig(n);
						} catch (e) {
							m(e);
						}
					}, s = (t) => {
						this.#u === i && this.#t.dataChannel === e && (o(t), d(), this.#m(t));
					};
					return e.addEventListener("open", r), e.addEventListener("error", s), () => {
						e.removeEventListener("open", r), e.removeEventListener("error", s), t?.();
					};
				};
				this.#s = h(f);
				let g = this.options.audioElement ?? document.createElement("audio");
				g.autoplay = !0, this.#o = (e) => {
					g.srcObject = e.streams[0];
				}, l.ontrack = this.#o;
				let _ = this.options.mediaStream ?? await navigator.mediaDevices.getUserMedia({ audio: !0 });
				if (!u()) {
					if (!this.options.mediaStream) for (let e of _.getAudioTracks()) try {
						e.stop();
					} catch (e) {
						this.#p(e);
					}
					return;
				}
				let v = _.getAudioTracks();
				if (this.options.mediaStream || (this.#a = v), l.addTrack(v[0]), this.options.changePeerConnection) {
					let e = l, t = await this.options.changePeerConnection(l);
					if (!u()) return;
					if (e !== t) {
						let n = this.#s, r;
						try {
							r = t.createDataChannel("oai-events");
						} catch (e) {
							try {
								t.close();
							} catch (e) {
								this.#p(e);
							}
							throw e;
						}
						l = t, this.#t = {
							...this.#t,
							peerConnection: l,
							dataChannel: r
						};
						try {
							this.#s = h(r), l.ontrack || (l.ontrack = this.#o), m(l);
							let e = l.getSenders().map((e) => e.track), t = this.#a;
							this.#a = t.filter((t) => e.includes(t));
							for (let n of t) if (!e.includes(n)) try {
								n.stop();
							} catch (e) {
								this.#p(e);
							}
						} finally {
							n?.(), e.onconnectionstatechange = null, e.ontrack === this.#o && (e.ontrack = null);
							try {
								f.close();
							} finally {
								e.close();
							}
						}
					} else m(l);
				}
				this.#i && this.mute(!0);
				let y = await l.createOffer();
				if (!u() || (await l.setLocalDescription(y), !u())) return;
				if (!y.sdp) throw Error("Failed to create offer");
				let b = await fetch(s, {
					method: "POST",
					body: y.sdp,
					headers: {
						"Content-Type": "application/sdp",
						Authorization: `Bearer ${t}`,
						"X-OpenAI-Agents-SDK": Be["X-OpenAI-Agents-SDK"]
					}
				});
				if (!u()) return;
				if (!b.ok) {
					let e = await dt(b);
					if (!u()) return;
					throw Error(`Realtime call request failed with status ${b.status}${e}`);
				}
				p = b.headers?.get("Location")?.split("/").pop(), this.#t = {
					...this.#t,
					callId: p
				};
				let ee = await b.text();
				if (!u()) return;
				let te = {
					type: "answer",
					sdp: ee
				};
				await l.setRemoteDescription(te);
			} catch (e) {
				o(e), d() ? this.#m(e) : this.#p(e);
			}
		};
		return this.#l = () => {
			o(/* @__PURE__ */ Error("Connection closed before setup completed")), d();
		}, this.#c = s.finally(() => {
			this.#u === i && (this.#c = void 0, this.#l = void 0);
		}), f(), this.#c;
	}
	sendEvent(e) {
		this.#h(), e.type === "response.create" ? this.#f.requestResponseCreate(e, { manual: !0 }) : (e.type === "response.cancel" && this.#f.beginCancelResponse(), this.#g(e));
	}
	requestResponse(e) {
		this.#h(), this.#f.requestResponseCreate({
			type: "response.create",
			...e ? { response: e } : {}
		}, { manual: e !== void 0 });
	}
	#h() {
		if (!this.#t.dataChannel || this.#t.dataChannel.readyState !== "open") throw Error("WebRTC data channel is not connected. Make sure you call `connect()` before sending events.");
	}
	#g(e) {
		this.#h(), this.#t.dataChannel.send(JSON.stringify(e));
	}
	#_(e) {
		if (this.#t.peerConnection === e) switch (e.connectionState) {
			case "connected":
				this.#y();
				break;
			case "disconnected":
				this.#v(e);
				break;
			case "failed":
			case "closed": this.#y(), this.close();
		}
	}
	#v(e) {
		this.#y(), this.#d = setTimeout(() => {
			this.#t.peerConnection === e && e.connectionState === "disconnected" && this.close();
		}, lt);
	}
	#y() {
		this.#d !== void 0 && (clearTimeout(this.#d), this.#d = void 0);
	}
	mute(e) {
		this.#i = e, this.#t.peerConnection && this.#t.peerConnection.getSenders().forEach((t) => {
			t.track && (t.track.enabled = !e);
		});
	}
	_afterAudioDoneEvent() {
		this.#r = !1;
	}
	close() {
		this.#y(), this.#l?.();
		let { dataChannel: e, peerConnection: t } = this.#t, n = this.#a, r = this.#o, i = this.#s;
		this.#a = [], this.#o = void 0, this.#s = void 0;
		let a = this.#t.status !== "disconnected";
		this.#t = {
			status: "disconnected",
			peerConnection: void 0,
			dataChannel: void 0,
			callId: void 0
		};
		let o, s = (e) => {
			try {
				e();
			} catch (e) {
				o ??= e;
			}
		};
		s(() => this.#f.releaseWaiters()), this.#r = !1, s(() => i?.()), e && s(() => e.close());
		for (let e of n) s(() => e.stop());
		if (t && (s(() => {
			t.onconnectionstatechange = null;
		}), s(() => {
			t.ontrack === r && (t.ontrack = null);
		}), s(() => t.close())), a && (s(() => this.emit("connection_change", this.#t.status)), s(() => this._onClose())), o) throw o;
	}
	interrupt() {
		this.#r && this.#f.beginCancelResponse() && (this.#g({ type: "response.cancel" }), this.#r = !1), this.#g({ type: "output_audio_buffer.clear" });
	}
};
async function dt(e) {
	try {
		let t = await e.text();
		if (t) {
			try {
				let e = JSON.parse(t)?.error?.message;
				if (typeof e == "string" && e) return `: ${e}`;
			} catch {}
			return `: ${t}`;
		}
	} catch {}
	return e.statusText ? `: ${e.statusText}` : "";
}
// dist/shims/shims-browser.mjs
var ft = globalThis.WebSocket;
function pt() {
	return !0;
}
// dist/openaiRealtimeWebsocket.mjs
var mt = Symbol.for("openai.agents.realtime.playbackEvent");
function X(e, t) {
	return e !== void 0 && e.response_id === t.response_id && e.item_id === t.item_id && e.content_index === t.content_index;
}
function ht(e) {
	return e[mt];
}
function gt(e, t) {
	return typeof t == "string" ? t.startsWith("g711_") ? e / 8 : e / 24 / 2 : t?.type === "audio/pcmu" || t?.type === "audio/pcma" ? e / 8 : t?.type === "audio/pcm" ? e / 2 / (t.rate ?? 24e3) * 1e3 : e / 24 / 2;
}
var Z = class extends Y {
	#e;
	#t;
	#n;
	#r = {
		status: "disconnected",
		websocket: void 0
	};
	#i;
	#a = { sessionAttached: !1 };
	#o;
	#s;
	#c = /* @__PURE__ */ new Map();
	_firstAudioTimestamp;
	_audioLengthMs = 0;
	#l;
	#u;
	#d;
	#f = new ct((e) => this.#w(e), (e) => this._onError(e));
	#p() {
		this.#o = void 0, this._firstAudioTimestamp = void 0, this._audioLengthMs = 0;
	}
	#m(e) {
		if (e && this.#r.websocket !== e || (this.#f.releaseWaiters(), this.#s = void 0, this.#c.clear(), this.#p(), this.#r.status === "disconnected")) return;
		this.#r = {
			status: "disconnected",
			websocket: void 0
		};
		let t;
		try {
			this.emit("connection_change", this.#r.status);
		} catch (e) {
			t = e;
		}
		try {
			this._onClose();
		} catch (e) {
			t ??= e;
		}
		if (t) throw t;
	}
	#h(e) {
		try {
			this._onError(e);
		} catch {}
	}
	#g(e) {
		this.currentModel = e.previousModel, this.#e = e.previousApiKey, this.#t = e.previousUrl, this.#n = e.previousDefaultUrl;
	}
	#_(e) {
		return this.#d === e && (this.#g(e), this.#d = void 0, !0);
	}
	#v(e, t) {
		e.failureSelected || (e.failureSelected = !0, e.selectedFailure = t);
	}
	#y(e) {
		return e.failureSelected ? e.selectedFailure : e.cancellationError;
	}
	#b(e) {
		let t;
		try {
			this.#m(e);
		} catch (e) {
			t = e;
		}
		try {
			e?.close();
		} catch (e) {
			t ??= e;
		}
		if (t) throw t;
	}
	constructor(e = {}) {
		super(e), Object.defineProperty(this, mt, { value: this.#a }), this.#t = e.url, this.#n = e.url, this.#i = e.useInsecureApiKey ?? !1, this.#l = e.createWebSocket, this.#u = e.skipOpenEventListeners ?? !1;
	}
	getCommonRequestHeaders() {
		return Be;
	}
	get status() {
		return this.#r.status;
	}
	get connectionState() {
		return this.#r;
	}
	get muted() {
		return null;
	}
	get currentItemId() {
		return this.#o?.item_id;
	}
	_onAudio(e) {
		this.emit("audio", e);
	}
	#x(e, t, n) {
		let r = this.#a[e];
		this.#a[e] = t;
		try {
			n();
		} finally {
			this.#a[e] = r;
		}
	}
	_afterAudioDoneEvent() {
		let e = this.#o;
		e && this.#a.audio_done?.(e) && (e.generationDone = !0);
	}
	async #S(e, t, n, r) {
		if (this.#r.websocket) throw new l("WebSocket is already connected or connecting.");
		if (!this.#e) throw new l("API key is not set. Please call `connect()` with an API key first.");
		if (pt() && !this.#e.startsWith("ek_") && !this.#i) throw new l("Using the WebSocket connection in a browser environment requires an ephemeral client key. If you have to use a regular API key, set the `useInsecureApiKey` option to true.");
		let i = null;
		if (this.#l) i = await this.#l({
			url: this.#t,
			apiKey: this.#e
		});
		else {
			let e = [
				"realtime",
				"openai-insecure-api-key." + this.#e,
				Ve
			];
			i = new ft(this.#t, e);
		}
		if (this.#d !== r) {
			try {
				i.close();
			} catch (e) {
				this.#h(e);
			}
			throw r.cancellationError;
		}
		this.#r = {
			status: "connecting",
			websocket: i
		}, this.emit("connection_change", this.#r.status);
		let a = () => {
			let n = () => this.#d === r && this.#r.websocket === i;
			if (n()) {
				this.#r = {
					status: "connected",
					websocket: i
				};
				try {
					if (this.emit("connection_change", this.#r.status), !n() || (this._onOpen(), !n())) {
						t(r.cancellationError);
						return;
					}
				} catch (e) {
					t(e);
					return;
				}
				e();
			}
		};
		this.#u === !0 ? a() : i.addEventListener("open", a), i.addEventListener("error", (e) => {
			if (this.#r.websocket === i) {
				t(e), this.#_(r), this.#h(e);
				try {
					this.#b(i);
				} catch (e) {
					this.#h(e);
				}
			}
		}), i.addEventListener("message", (e) => {
			if (this.#r.websocket !== i) return;
			let { data: t } = q(e);
			if (t?.type === "response.created") {
				this.#f.markResponseCreated();
				let { id: e, audio: n } = t.response;
				t.response.conversation_id !== null && (this.#s = e), e && this.#c.set(e, {
					format: n?.output?.format ?? this._rawSessionConfig?.audio?.output?.format,
					interrupted: !1
				});
			} else if (t?.type === "response.done") {
				this.#f.markResponseDone();
				let { id: e } = t.response;
				e && this.#c.delete(e), this.#s === e && (this.#s = void 0);
			}
			if (t?.type === "response.output_audio.done") {
				let n = this.#o;
				this.#x("audio_done", (e = n) => this.#r.websocket === i && this.#o === n && (!e || X(e, t)), () => this._onMessage(e));
				return;
			}
			let r = t?.type === "response.output_audio.delta" ? t : void 0, a = r && this.#c.get(r.response_id), o = r && X(this.#o, r) ? this.#o : void 0;
			if (o && o.undeliveredDeltas++, this._onMessage(e), this.#r.websocket === i && t) {
				if (t.type === "error" && this.#f.handleResponseCreateError(t), t.type === "response.output_audio.delta") {
					if (a?.interrupted) return;
					let e = this.#o;
					e && X(e, t) || (this.#p(), e = {
						response_id: t.response_id,
						item_id: t.item_id,
						content_index: t.content_index,
						interrupting: !1,
						generationDone: !1,
						undeliveredDeltas: 0
					}, this.#o = e), e !== o && e.undeliveredDeltas++, this._firstAudioTimestamp === void 0 && (this._firstAudioTimestamp = Date.now(), this._audioLengthMs = 0);
					let n = je(t.delta), r = a?.format ?? this._rawSessionConfig?.audio?.output?.format, i = gt(n.byteLength, r), s = {
						type: "audio",
						data: n,
						responseId: t.response_id
					}, c = !1, l = () => {
						c || this.#o !== e || (c = !0, e.undeliveredDeltas--, this._audioLengthMs += i);
					}, u = {
						part: e,
						interrupted: !1,
						isCurrent: () => this.#o === e && !a?.interrupted,
						deliver: l
					};
					this.#a.sessionAttached || l(), this.#x("audio", u, () => this._onAudio(s)), !c && !u.interrupted && u.isCurrent() && l();
				} else if (t.type === "input_audio_buffer.speech_started") {
					let e = this._rawSessionConfig?.audio?.input?.turn_detection?.interrupt_response ?? !1;
					this.interrupt(!e);
				} else if (t.type === "session.created") {
					this._tracingConfig = "tracing" in t.session ? t.session.tracing ?? null : null;
					let e = n.tracing === void 0 ? "auto" : n.tracing;
					this._updateTracingConfig(e);
				}
			}
		}), i.addEventListener("close", () => {
			if (this.#r.websocket === i) {
				this.#r.status === "connecting" && t(/* @__PURE__ */ Error("WebSocket closed before the connection was ready.")), this.#_(r);
				try {
					this.#m(i);
				} catch (e) {
					this.#h(e);
				}
			}
		});
	}
	async connect(e) {
		if (this.#d || this.#r.status !== "disconnected") throw new l("WebSocket is already connected or connecting.");
		let t, n = new Promise((e, n) => {
			t = n;
		}), r = {
			previousModel: this.currentModel,
			previousApiKey: this.#e,
			previousUrl: this.#t,
			previousDefaultUrl: this.#n,
			cancellationError: /* @__PURE__ */ Error("WebSocket connection was closed before setup completed."),
			failureSelected: !1,
			rejectCancellation: t
		};
		this.#d = r;
		let i = async () => {
			try {
				let t = e.model ?? this.currentModel;
				this.currentModel = t;
				let n = await this._getApiKey(e);
				if (this.#d !== r) throw this.#y(r);
				this.#e = n;
				let i = e.callId, a;
				e.url ? (a = e.url, this.#n = e.url) : a = i ? `wss://api.openai.com/v1/realtime?call_id=${i}` : this.#n ? this.#n : `wss://api.openai.com/v1/realtime?model=${this.currentModel}`, this.#t = a;
				let o = {
					...e.initialSessionConfig || {},
					model: this.currentModel
				};
				if (await new Promise((e, t) => {
					let n = () => {
						r.rejectSetup === i && (r.rejectSetup = void 0), e();
					}, i = (e) => {
						this.#v(r, e), r.rejectSetup === i && (r.rejectSetup = void 0), t(e);
					};
					r.rejectSetup = i, this.#S(n, i, o, r).catch(i);
				}), this.#d !== r || this.#r.status !== "connected" || (await this.updateSessionConfig(o), this.#d !== r || this.#r.status !== "connected")) throw this.#y(r);
			} catch (e) {
				if (this.#v(r, e), this.#d === r) {
					let e = this.#r.websocket;
					this.#_(r);
					try {
						this.#b(e);
					} catch (e) {
						this.#h(e);
					}
				}
				throw this.#y(r);
			}
		};
		try {
			await Promise.race([i(), n]);
		} finally {
			this.#d === r && (this.#d = void 0);
		}
	}
	sendEvent(e) {
		this.#C(), e.type === "response.create" ? this.#f.requestResponseCreate(e, { manual: !0 }) : (e.type === "response.cancel" && this.#f.beginCancelResponse(), this.#w(e));
	}
	requestResponse(e) {
		this.#C(), this.#f.requestResponseCreate({
			type: "response.create",
			...e ? { response: e } : {}
		}, { manual: e !== void 0 });
	}
	close() {
		let e = this.#d;
		if (e) {
			let t = this.#y(e);
			this.#_(e), e.rejectSetup?.(t), e.rejectCancellation(t);
		}
		let t = this.#r.websocket;
		this.#b(t);
	}
	mute(e) {
		throw Error("Mute is not supported for the WebSocket transport. You have to mute the audio input yourself.");
	}
	sendAudio(e, t = {}) {
		this.#r.status === "connected" && super.sendAudio(e, t);
	}
	_cancelResponse() {
		this.#f.beginCancelResponse() && this.#w({ type: "response.cancel" });
	}
	_interrupt(e, t = !0) {
		if (e < 0) return;
		let n = this.#r.websocket, r = this.#o, i = this._audioLengthMs ?? 1e400;
		t && this._cancelResponse(), this.#o === r && this.#x("audio_interrupted", () => this.#o === r, () => this.emit("audio_interrupted")), r?.generationDone && r.undeliveredDeltas === 0 && e >= i || this.#r.websocket !== n || this.sendEvent({
			type: "conversation.item.truncate",
			item_id: r?.item_id,
			content_index: r?.content_index,
			audio_end_ms: Math.max(0, Math.floor(Math.min(e, i)))
		});
	}
	interrupt(e) {
		let t = this.#o, n = e === void 0;
		if (n) {
			let e = this.#s ?? (this.#c.size === 1 ? this.#c.keys().next().value : void 0);
			for (let n of [e, t?.response_id]) {
				let e = n && this.#c.get(n);
				e && (e.interrupted = !0);
			}
		}
		if (!t?.item_id || t.interrupting || typeof this._firstAudioTimestamp != "number") {
			n && this._cancelResponse();
			return;
		}
		let r = Date.now() - this._firstAudioTimestamp;
		if (r >= 0) {
			t.interrupting = !0;
			try {
				this._interrupt(r, e ?? !0);
			} finally {
				t.interrupting = !1;
			}
		}
		this.#o === t && this.#p();
	}
	#C() {
		if (!this.#r.websocket) throw Error("WebSocket is not connected. Make sure you call `connect()` before sending events.");
	}
	#w(e) {
		this.#C(), this.#r.websocket.send(JSON.stringify(e));
	}
}, _t = Symbol("backgroundResult");
function vt(e) {
	return {
		[_t]: !0,
		content: e
	};
}
function yt(e) {
	return typeof e == "object" && !!e && _t in e;
}
function bt(e) {
	return e.type === "function" || e.type === "hosted_tool" && e.name === "hosted_mcp";
}
function xt(e, t) {
	let n = /* @__PURE__ */ new Map();
	for (let t of e) {
		let e = n.get(t.name) ?? [];
		e.push("function tool"), n.set(t.name, e);
	}
	for (let e of t) {
		let t = n.get(e.toolName) ?? [];
		t.push("handoff"), n.set(e.toolName, t);
	}
	let r = [...n.entries()].filter(([, e]) => e.length > 1).sort(([e], [t]) => e.localeCompare(t)).map(([e, t]) => `'${e}' (${St(t)})`);
	if (r.length === 0) return;
	let i = r.length === 1 ? "name" : "names";
	throw new l(`Duplicate Realtime tool ${i} found: ${r.join(", ")}. Realtime function tool and handoff names must be unique. Rename one of them before starting the session.`);
}
function St(e) {
	let t = /* @__PURE__ */ new Map();
	for (let n of e) t.set(n, (t.get(n) ?? 0) + 1);
	let n = [...t.entries()].map(([e, t]) => t === 1 ? e : `${t} ${e}s`);
	return n.length === 1 ? n[0] : n.length === 2 ? `${n[0]} and ${n[1]}` : `${n.slice(0, -1).join(", ")}, and ${n.at(-1)}`;
}
function Ct(e) {
	if (e.type === "function") {
		if (e.allowedCallers?.includes("programmatic")) throw new l(`Realtime does not support function tool '${e.name}' with allowedCallers including 'programmatic'. Programmatic Tool Calling is only supported with the Responses API.`);
		if (e.outputSchema !== void 0) throw new l(`Realtime does not support function tool '${e.name}' with outputSchema. Function tool outputSchema is only supported with the Responses API.`);
		return e;
	}
	if (e.type === "hosted_tool" && e.name === "hosted_mcp") {
		if (e.providerData.allowed_callers?.includes("programmatic")) throw new l(`Realtime does not support hosted MCP tool '${e.providerData.server_label}' with allowedCallers including 'programmatic'. Programmatic Tool Calling is only supported with the Responses API.`);
		let t = e.providerData.server_url && e.providerData.server_url.length > 0 ? e.providerData.server_url : void 0, n = e.providerData.require_approval === void 0 ? void 0 : he(e.providerData.require_approval);
		return {
			type: "mcp",
			server_label: e.providerData.server_label,
			server_url: t,
			headers: e.providerData.headers,
			allowed_tools: e.providerData.allowed_tools,
			...n === void 0 ? {} : { require_approval: n }
		};
	}
	throw new l(`Invalid tool type: ${e}`);
}
// dist/realtimeSession.mjs
function wt(e) {
	let t = J;
	return JSON.parse(JSON.stringify({
		...t,
		audio: {
			...t.audio,
			input: {
				...t.audio?.input,
				format: e ?? t.audio?.input?.format
			},
			output: {
				...t.audio?.output,
				format: e ?? t.audio?.output?.format
			}
		}
	}));
}
function Tt(e) {
	if (e?.preApprovalInputGuardrails !== void 0 && typeof e.preApprovalInputGuardrails != "boolean") throw new l("toolExecution.preApprovalInputGuardrails must be a boolean when provided.");
	return e;
}
var Q = "Tool execution was not approved.";
function $(e) {
	let t = e.callId || e.id || "";
	return t === e.callId ? e : {
		...e,
		callId: t
	};
}
function Et(e) {
	let t = e.providerData?.response;
	if (typeof t != "object" || !t) return;
	let n = t.id;
	return typeof n == "string" ? n : void 0;
}
function Dt(e) {
	return e instanceof Error ? e.message : String(e);
}
var Ot = class e extends t {
	initialAgent;
	options;
	#e;
	#t;
	#n;
	#r;
	#i = /* @__PURE__ */ new Map();
	#a;
	#o = /* @__PURE__ */ new Map();
	#s = /* @__PURE__ */ new WeakMap();
	#c = /* @__PURE__ */ new Map();
	#l = /* @__PURE__ */ new Map();
	#u = /* @__PURE__ */ new Map();
	#d = /* @__PURE__ */ new Map();
	#f = /* @__PURE__ */ new Map();
	#p;
	#m = [];
	#h;
	#g = /* @__PURE__ */ new Map();
	#_ = [];
	#v;
	#y = {};
	#b;
	#x = 0;
	#S = 0;
	#C;
	#w;
	#T = /* @__PURE__ */ new Map();
	#E = [];
	#D = null;
	#O;
	#k = !0;
	#A;
	#j = !1;
	constructor(e, t = {}) {
		super(), this.initialAgent = e, this.options = t, this.#e = t.transport === void 0 && Ie() || t.transport === "webrtc" ? new ut() : t.transport === "websocket" || t.transport === void 0 ? new Z() : t.transport, this.#O = this.#e.getDefaultAudioFormat?.(), this.#D = wt(this.#O), this.#t = e, this.#p = new a({
			...t.context ?? {},
			history: this.#_
		}), this.#m = (t.outputGuardrails ?? []).map(qe), this.#h = Ke(t.outputGuardrailSettings ?? {}), this.#v = t.historyStoreAudio ?? !1, this.#k = t.automaticallyTriggerResponseForMcpToolCalls ?? !0, this.#A = Tt(t.toolExecution);
	}
	get transport() {
		return this.#e;
	}
	get currentAgent() {
		return this.#t;
	}
	get usage() {
		return this.#p.usage;
	}
	get context() {
		return this.#p;
	}
	get muted() {
		return this.#e.muted;
	}
	get history() {
		return this.#_;
	}
	get availableMcpTools() {
		return this.#E;
	}
	async #M(e) {
		let [t, n] = await Promise.all([e.getEnabledHandoffs(this.#p), e.getAllTools(this.#p)]), r = t.map((e) => e.getHandoffAsFunctionTool()), i = n.filter(bt), a = i.filter((e) => e.type === "function");
		xt(a, t);
		let o = e.tools !== void 0 || e.mcpServers !== void 0, s = t.length > 0;
		return {
			agent: e,
			toolDefinitions: o || s ? [...i.map(Ct), ...r] : void 0,
			dispatchSnapshot: {
				agent: e,
				functionTools: a,
				handoffs: t
			}
		};
	}
	#N(e) {
		this.#t = e.agent, this.#n = e.toolDefinitions, this.#r = e.dispatchSnapshot, this.#ne();
	}
	async #P(e) {
		let t = await this.#M(e);
		this.#N(t);
	}
	#F(e) {
		let t = this.#i.get(e);
		if (t) return t;
		let n = this.#a ?? this.#r;
		return this.#a = void 0, n && this.#i.set(e, n), n;
	}
	async #I(e, t = {}, n, r) {
		let i = n?.agent ?? this.#t, a = n?.toolDefinitions ?? this.#n, o = t ?? {}, s = this.options.config ?? {}, c = await i.getSystemPrompt(this.#p), l = (e) => e.audio?.output?.voice, u = this.options.tracingDisabled || de() ? null : this.options.workflowName ? { workflow_name: this.options.workflowName } : "auto";
		u !== null && u !== "auto" ? (this.options.groupId && (u.group_id = this.options.groupId), this.options.traceMetadata && (u.metadata = this.options.traceMetadata)) : (this.options.groupId || this.options.traceMetadata) && U.warn("In order to set traceMetadata or a groupId you need to specify a workflowName.");
		let d = l(o) ?? l(s), f = o.voice ?? s.voice, p = d === void 0 ? f === void 0 ? i.voice : f : d, m = {
			...this.#D ?? {},
			...s,
			...o
		};
		if (this.#O !== void 0) {
			let e = Ge(m);
			m = {
				...e,
				audio: {
					...e.audio,
					input: {
						...e.audio?.input,
						format: e.audio?.input?.format ?? this.#O
					},
					output: {
						...e.audio?.output,
						voice: p,
						format: e.audio?.output?.format ?? this.#O
					}
				}
			};
		}
		let h = {
			...m,
			instructions: c,
			voice: p,
			model: this.options.model,
			tools: a,
			tracing: u,
			prompt: typeof i.prompt == "function" ? await i.prompt(this.#p, i) : i.prompt
		};
		return (r === void 0 || r === this.#S) && (this.#D = h), e === "update" && a?.length === 0 && !h.prompt ? {
			...h,
			providerData: {
				...h.providerData,
				tools: []
			}
		} : h;
	}
	async getInitialSessionConfig(e = {}) {
		return await this.#P(this.initialAgent), this.#I("initial", {
			...this.options.config ?? {},
			...e ?? {}
		});
	}
	static async computeInitialSessionConfig(t, n = {}, r = {}) {
		let i = new e(t, n);
		try {
			return await i.getInitialSessionConfig(r);
		} finally {
			i.close();
		}
	}
	async updateAgent(e) {
		let t = this.#S, n = () => t === this.#S, r = await this.#M(e);
		if (!n() || (this.#t.emit("agent_handoff", this.#p, e), !n()) || (this.emit("agent_handoff", this.#p, this.#t, e), !n())) return e;
		this.#N(r);
		let i = await this.#I("update", {}, r, t);
		return n() && await this.#e.updateSessionConfig(i), e;
	}
	async #L(e, t, n, r) {
		if (!this.#H(r)) return;
		let i = await t.onInvokeHandoff(this.#p, e.arguments);
		if (!this.#H(r)) return;
		let a = await this.#M(i);
		if (!this.#H(r)) return;
		let o = await this.#I("update", {}, a, r.connectionGeneration);
		if (!this.#H(r) || (await this.#e.updateSessionConfig(o), !this.#H(r)) || (n.emit("agent_handoff", this.#p, i), !this.#H(r)) || (this.emit("agent_handoff", this.#p, n, i), !this.#H(r))) return;
		this.#N(a);
		let s = oe(i);
		return this.#V(n, r, e, s, !0), i;
	}
	#R(e) {
		let t = this.#o.get(e);
		return t || (t = /* @__PURE__ */ new Map(), this.#o.set(e, t)), t;
	}
	#z(e) {
		let t = this.#l.get(e);
		return t || (t = /* @__PURE__ */ new Map(), this.#l.set(e, t)), t;
	}
	#B(e, t) {
		let n = this.#o.get(e);
		n?.delete(t), n?.size === 0 && this.#o.delete(e);
	}
	#V(e, t, n, r, i) {
		if (!this.#H(t)) return;
		let a = this.#d.get(e);
		if (a || (a = /* @__PURE__ */ new Set(), this.#d.set(e, a)), a.has(t.callId)) return;
		let o = this.#u.get(e);
		o || (o = /* @__PURE__ */ new Map(), this.#u.set(e, o)), o.set(t.callId, {
			fingerprint: t.fingerprint,
			output: r,
			startResponse: i
		}), a.add(t.callId);
		try {
			this.#e.sendFunctionCallOutput(n, r, i);
		} finally {
			a.delete(t.callId), a.size === 0 && this.#d.delete(e);
		}
	}
	#H(e) {
		return e.connectionGeneration === this.#S && e.connectionGeneration === this.#C;
	}
	async #U(e, t, n, i) {
		if (!this.#H(t)) return;
		let a = this.#u.get(e)?.get(t.callId);
		if (a) {
			if (a.fingerprint !== t.fingerprint) throw new r(`Tool call ID ${t.callId} was reused for a different realtime invocation after completion.`);
			this.#V(e, t, n, a.output, a.startResponse);
			return;
		}
		let o = this.#G(e), s = o.get(t.callId);
		if (s) {
			if (s.fingerprint !== t.fingerprint) throw new r(`Tool call ID ${t.callId} was reused for a different realtime invocation while execution was active.`);
			let i = await s.completion;
			i && t.connectionGeneration === this.#S && this.#V(e, t, n, i.output, i.startResponse);
			return;
		}
		let c = () => {}, l = new Promise((e) => {
			c = e;
		}), u = {
			fingerprint: t.fingerprint,
			completion: l,
			resolve: c
		};
		o.set(t.callId, u);
		try {
			this.#H(t) && await i();
		} finally {
			c(this.#u.get(e)?.get(t.callId)), o.get(t.callId) === u && o.delete(t.callId), o.size === 0 && this.#f.get(e) === o && this.#f.delete(e);
		}
	}
	#W(e, t) {
		let n = this.#f.get(e), i = n?.get(t.callId);
		if (i) {
			if (i.fingerprint !== t.fingerprint) throw new r(`Tool call ID ${t.callId} changed while transferring realtime approval ownership.`);
			i.resolve(void 0), n?.delete(t.callId), n?.size === 0 && this.#f.get(e) === n && this.#f.delete(e);
		}
	}
	#G(e) {
		let t = this.#f.get(e);
		return t || (t = /* @__PURE__ */ new Map(), this.#f.set(e, t)), t;
	}
	#K(e, t, n) {
		let r = ve(this.#p, e, t, n.callId);
		r && this.#c.set(r, n.fingerprint);
	}
	#q() {
		for (let e of this.#f.values()) for (let t of e.values()) t.resolve(void 0);
		g(this.#p, this.#c), this.#c.clear(), this.#o.clear(), this.#l.clear(), this.#u.clear(), this.#d.clear(), this.#f.clear();
	}
	async #J(e, t, n, r = "function") {
		let i = ae(this.#p, n, e, t);
		if (typeof i == "string") return i;
		let { toolErrorFormatter: a } = this.options;
		if (!a) return Q;
		try {
			let n = await a({
				kind: "approval_rejected",
				toolType: r,
				toolName: e.name,
				callId: t.callId,
				defaultMessage: Q,
				runContext: this.#p
			});
			if (typeof n == "string") return n;
			n !== void 0 && U.warn("toolErrorFormatter returned a non-string value. Falling back to the default tool approval rejection message.");
		} catch (e) {
			let t = U.dontLogToolData ? re(e) : Dt(e);
			U.warn(`toolErrorFormatter threw while formatting approval rejection: ${t}`);
		}
		return Q;
	}
	async #Y(e, t, n, i, a) {
		let o = $(e), s = {
			...k(this.#p, n, t, o),
			connectionGeneration: this.#S
		}, c = this.#o.get(n)?.get(s.callId);
		if (c) {
			if (c.fingerprint !== s.fingerprint) throw new r(`Tool call ID ${s.callId} was reused for a different realtime invocation while approval was pending.`);
		} else await this.#U(n, s, o, () => this.#X(o, t, n, i, s, a));
	}
	async #X(e, t, n, r, i, a) {
		if (!this.#H(i)) return;
		this.#p.context.history = JSON.parse(JSON.stringify(this.#_));
		let s = e.arguments, c = se(t), l;
		try {
			t.parameters && (s = fe(t.parameters) ? t.parameters.parse(s) : JSON.parse(s));
		} catch (e) {
			if (!c) throw e;
			l = e;
		}
		let u = c ? ie(this.context, n, t, e) : void 0;
		c && u !== !1 && l === void 0 && (a ??= ge(t, e.arguments), a?.result.success && (s = ee(a.result.value)));
		let d = c && (l !== void 0 || a?.result.success === !1 || !ce(s)) || u !== void 0 || await t.needsApproval(this.#p, s, e.callId);
		if (!this.#H(i)) return;
		if (d) {
			let s = u ?? ie(this.context, n, t, e);
			if (s === !1) {
				if (this.#B(n, e.callId), this.emit("agent_tool_start", this.#p, n, t, { toolCall: e }), !this.#H(i) || (n.emit("agent_tool_start", this.#p, t, { toolCall: e }), !this.#H(i))) return;
				let r = await this.#J(t, e, n);
				if (!this.#H(i)) return;
				this.#V(n, i, e, r, !0), this.emit("agent_tool_end", this.#p, n, t, r, { toolCall: e }), n.emit("agent_tool_end", this.#p, t, r, { toolCall: e });
				return;
			}
			if (s === void 0) {
				if (this.#A?.preApprovalInputGuardrails === !0) {
					let r = await E({
						guardrails: t.inputGuardrails,
						context: this.#p,
						agent: n,
						toolCall: e
					});
					if (!this.#H(i)) return;
					if (r.type === "reject") {
						this.#V(n, i, e, r.message, !0);
						return;
					}
				}
				let s = { ...e }, c = new o(s, n), l = new o({ ...s }, n), u = m(this.#p, c, l);
				this.#R(n).set(e.callId, {
					toolCall: s,
					tool: t,
					agent: n,
					dispatchSnapshot: r,
					approvalItem: c,
					perCallApproval: u,
					fingerprint: i.fingerprint,
					connectionGeneration: i.connectionGeneration,
					preparedInput: a
				}), this.#s.set(l, {
					kind: "function",
					connectionGeneration: i.connectionGeneration,
					agent: n,
					callId: i.callId,
					fingerprint: i.fingerprint,
					toolName: t.name,
					rawName: s.name,
					tool: t,
					trustedApprovalItem: c,
					decisionState: "pending"
				}), this.#W(n, i), this.emit("tool_approval_requested", this.#p, n, {
					type: "function_approval",
					tool: t,
					approvalItem: l
				});
				return;
			}
		}
		if (this.#B(n, e.callId), l !== void 0) {
			this.#V(n, i, e, "An error occurred while parsing tool arguments. Please try again with valid JSON.", !0);
			return;
		}
		let f = await E({
			guardrails: t.inputGuardrails,
			context: this.#p,
			agent: n,
			toolCall: e
		});
		if (!this.#H(i) || (this.emit("agent_tool_start", this.#p, n, t, { toolCall: e }), !this.#H(i)) || (n.emit("agent_tool_start", this.#p, t, { toolCall: e }), !this.#H(i))) return;
		this.#p.context.history = JSON.parse(JSON.stringify(this.#_));
		let p = { toolCall: e };
		a && be(p, a);
		let h = f.type === "reject" ? f.message : await le({
			tool: t,
			runContext: this.#p,
			input: e.arguments,
			details: p
		});
		if (!this.#H(i)) return;
		let g = f.type === "reject" ? h : await ye({
			guardrails: t.outputGuardrails,
			context: this.#p,
			agent: n,
			toolCall: e,
			toolOutput: h
		});
		if (!this.#H(i)) return;
		let _;
		yt(g) ? (_ = O(g.content), this.#V(n, i, e, _, !1)) : (_ = O(g), this.#V(n, i, e, _, !0)), this.emit("agent_tool_end", this.#p, n, t, _, { toolCall: e }), n.emit("agent_tool_end", this.#p, t, _, { toolCall: e });
	}
	async #Z(e, t) {
		let n = $(e), i = t.functionTools.find((e) => e.name === n.name), a = t.handoffs.find((e) => e.toolName === n.name), o = {
			...i ? k(this.#p, t.agent, i, n) : a ? Ce(this.#p, t.agent, a.toolName, n) : A(this.#p, t.agent, n.name, n),
			connectionGeneration: this.#S
		}, s = this.#o.get(t.agent)?.get(o.callId);
		if (s) {
			if (s.fingerprint !== o.fingerprint) throw new r(`Tool call ID ${o.callId} was reused for a different realtime invocation while approval was pending.`);
		} else await this.#U(t.agent, o, n, async () => {
			let [e, i] = await Promise.all([Promise.all(t.functionTools.map((e) => e.isEnabled(this.#p, t.agent))), Promise.all(t.handoffs.map((e) => e.isEnabled({
				runContext: this.#p,
				agent: t.agent
			})))]);
			if (!this.#H(o)) return;
			let a = {
				agent: t.agent,
				functionTools: t.functionTools.filter((t, n) => e[n]),
				handoffs: t.handoffs.filter((e, t) => i[t])
			};
			xt(a.functionTools, a.handoffs);
			let s = new Map(a.functionTools.map((e) => [e.name, e])), c = new Map(a.handoffs.map((e) => [e.toolName, e])), l = s.get(n.name);
			if (l) {
				this.#K(a.agent, l, o), await this.#X(n, l, a.agent, a, o);
				return;
			}
			let u = c.get(n.name);
			if (u) {
				await this.#L(n, u, a.agent, o);
				return;
			}
			let d = `Tool ${n.name} not found`;
			this.#V(a.agent, o, n, d, !1), this.emit("error", {
				type: "error",
				error: new r(d)
			});
		});
	}
	async #Q(e, t, n, r, a, o, s) {
		if (this.#m.length === 0) return;
		let c = {
			agent: r,
			agentOutput: e,
			context: this.#p
		}, l = (await Promise.all(this.#m.map((e) => e.run(c)))).find((e) => e.output.tripwireTriggered);
		if (l) {
			if (s !== this.#S || this.#y[t]) return;
			this.#y[t] = !0;
			let e = new i(`Output guardrail triggered: ${H(l.output.outputInfo)}`, l);
			if (this.emit("guardrail_tripped", this.#p, r, e, { itemId: n }), o !== this.#x || this.#b !== void 0 && this.#b !== t) return;
			a === "text" && this.#b === t ? this.#e.sendEvent({
				type: "response.cancel",
				response_id: t
			}) : a !== "text" && this.interrupt();
			let c = Je(l);
			this.sendMessage(c);
		}
	}
	#$(e, t, n, r, i, a = this.#x, o = this.#S) {
		this.#Q(e, t, n, i, r, a, o).catch((e) => {
			this.emit("error", {
				type: "error",
				error: e
			});
		});
	}
	#ee(e, t) {
		let { delta: n, itemId: r, responseId: i } = e;
		this.#b === void 0 && (this.#b = i, this.#F(i));
		let a = this.#g.get(i);
		a || (a = /* @__PURE__ */ new Map(), this.#g.set(i, a));
		let o = a.get(r) ?? {
			text: "",
			lastRunIndex: 0
		};
		if (o.text += n, a.set(r, o), this.#h.debounceTextLength < 0) return;
		let s = Math.floor(o.text.length / this.#h.debounceTextLength);
		if (s <= o.lastRunIndex) return;
		o.lastRunIndex = s;
		let c = this.#i.get(i)?.agent ?? this.#t;
		this.#$(o.text, i, r, t, c);
	}
	#te() {
		this.#e.on("*", (e) => {
			if (this.emit("transport_event", e), e.type === "conversation.item.input_audio_transcription.completed") try {
				let t = e;
				this.#_ = ze(this.#_, t, this.#v), this.#p.context.history = this.#_, this.emit("history_updated", this.#_);
			} catch (e) {
				this.emit("error", {
					type: "error",
					error: e
				});
			}
		}), this.#e.on("mcp_tools_listed", ({ serverLabel: e, tools: t }) => {
			try {
				this.#T.set(e, t ?? []), this.#ne();
			} catch (e) {
				this.emit("error", {
					type: "error",
					error: e
				});
			}
		});
		let e = ht(this.#e);
		e && (e.sessionAttached = !0), this.#e.on("audio", (t) => {
			let n = e?.audio;
			if (n && (n.interrupted || !n.isCurrent())) return;
			let r = n?.part;
			if (!this.#w || r && !X(this.#w.part, r)) {
				let e = { part: r };
				if (this.#w = e, this.emit("audio_start", this.#p, this.#t), n && (this.#w !== e || !n.isCurrent())) return;
			}
			n?.deliver(), this.emit("audio", t);
		}), this.#e.on("turn_started", (e) => {
			this.#w?.part || (this.#w = void 0);
			let t = Et(e);
			this.#b = t, this.#x += 1, this.#a = this.#r, t && this.#F(t), this.emit("agent_start", this.#p, this.#t), this.#t.emit("agent_start", this.#p, this.#t);
		}), this.#e.on("turn_done", (e) => {
			let t = e.response.id, n = this.#F(t)?.agent ?? this.#t, r = this.#x, i = this.#S;
			this.#b === t && (this.#b = void 0);
			let a = e.response.output ?? [], o = "", s = "", c = a.some((e) => e?.type === "message" && Array.isArray(e.content) && e.content.some((e) => e?.type === "output_audio" || e?.type === "audio")) ? "audio" : "text";
			for (let e = a.length - 1; e >= 0; e--) {
				let t = a[e], n = Ne(t);
				if (typeof n == "string") {
					o = n;
					let e = t?.id;
					s = typeof e == "string" ? e : "";
					break;
				}
			}
			if (!s && a.length > 0) {
				let e = a[a.length - 1];
				s = typeof e?.id == "string" ? e.id : "";
			}
			this.emit("agent_end", this.#p, n, o), n.emit("agent_end", this.#p, o), this.#$(o, t, s, c, n, r, i), this.#g.delete(t), this.#i.delete(t);
		}), this.#e.on("audio_done", () => {
			let t = e?.audio_done;
			(!t || t(this.#w?.part)) && (this.#w = void 0, this.emit("audio_stopped", this.#p, this.#t));
		}), this.#e.on("audio_transcript_delta", (e) => {
			try {
				this.#ee(e, "audio");
			} catch (e) {
				this.emit("error", {
					type: "error",
					error: e
				});
			}
		}), this.#e.on("output_text_delta", (e) => {
			try {
				this.#ee(e, "text");
			} catch (e) {
				this.emit("error", {
					type: "error",
					error: e
				});
			}
		}), this.#e.on("item_update", (e) => {
			try {
				let t = !this.#_.some((t) => t.itemId === e.itemId);
				if (this.#_ = ze(this.#_, e, this.#v), this.#p.context.history = this.#_, t) {
					let t = this.#_.find((t) => t.itemId === e.itemId);
					t && this.emit("history_added", t);
				}
				this.emit("history_updated", this.#_);
			} catch (e) {
				this.emit("error", {
					type: "error",
					error: e
				});
			}
		}), this.#e.on("item_deleted", (e) => {
			try {
				this.#_ = this.#_.filter((t) => t.itemId !== e.itemId), this.#p.context.history = this.#_, this.emit("history_updated", this.#_);
			} catch (e) {
				this.emit("error", {
					type: "error",
					error: e
				});
			}
		}), this.#e.on("function_call", async (e) => {
			try {
				if (this.#C !== this.#S) return;
				if (!e.responseId) throw new r("Realtime function call is missing a responseId and cannot be dispatched safely.");
				let t = this.#F(e.responseId);
				if (!t) throw new r("Realtime tool dispatch is unavailable before the session tool configuration is resolved.");
				await this.#Z(e, t);
			} catch (e) {
				C(U, "Error handling function call", e), this.emit("error", {
					type: "error",
					error: e
				});
			}
		}), this.#e.on("usage_update", (e) => {
			this.#p.usage.add(e);
		}), this.#e.on("audio_interrupted", () => {
			let t = e?.audio_interrupted;
			if (t && !t()) return;
			let n = e?.audio;
			n && (n.interrupted = !0), this.#w = void 0, this.emit("audio_interrupted", this.#p, this.#t);
		}), this.#e.on("error", (e) => {
			this.emit("error", e);
		}), this.#e.on("mcp_tool_call_completed", (e) => {
			this.emit("mcp_tool_call_completed", this.#p, this.#t, e), this.#k && (this.#e.requestResponse ? this.#e.requestResponse() : this.#e.sendEvent({ type: "response.create" }));
		}), this.#e.on("mcp_approval_request", (e) => {
			try {
				if (this.#C !== this.#S) return;
				let t = this.#t, n = He(t, e);
				if (n.rawItem.type !== "hosted_tool_call") throw new r("Realtime MCP approval could not be normalized safely.");
				let i = n.rawItem.name, a = A(this.#p, t, i, n.rawItem), o = this.#z(t), s = o.get(a.callId);
				if (s) {
					if (s.fingerprint !== a.fingerprint) throw new r(`Tool call ID ${a.callId} was reused for a different realtime MCP approval invocation.`);
					return;
				}
				let c = He(t, e), l = {
					kind: "mcp",
					connectionGeneration: this.#S,
					agent: t,
					callId: a.callId,
					fingerprint: a.fingerprint,
					toolName: i,
					rawName: n.rawItem.name,
					trustedApprovalItem: n,
					decisionState: "pending"
				};
				this.#s.set(c, l), o.set(a.callId, l), this.emit("tool_approval_requested", this.#p, t, {
					type: "mcp_approval_request",
					approvalItem: c
				});
			} catch (e) {
				C(U, "Error handling MCP approval request", e), this.emit("error", {
					type: "error",
					error: e
				});
			}
		});
	}
	#ne() {
		let e = this.#n?.filter((e) => e.type === "mcp"), t = (e) => {
			let t = e.allowed_tools;
			if (t) {
				if (Array.isArray(t)) return t;
				if (t && Array.isArray(t.tool_names)) return t.tool_names;
			}
		}, n = /* @__PURE__ */ new Map();
		for (let r of e) {
			let e = this.#T.get(r.server_label) ?? [], i = t(r);
			for (let t of e) i && !i.includes(t.name) || n.has(t.name) || n.set(t.name, t);
		}
		let r = Array.from(n.values()), i = this.#E;
		(i.length !== r.length || JSON.stringify(i.map((e) => e.name).sort()) !== JSON.stringify(r.map((e) => e.name).sort())) && (this.#E = r, this.emit("mcp_tools_changed", this.#E));
	}
	async connect(e) {
		this.#S += 1;
		let t = this.#S;
		if (this.#C = void 0, this.#q(), this.#x = 0, this.#b = void 0, this.#w = void 0, this.#g.clear(), this.#y = {}, this.#a = void 0, this.#i.clear(), await this.#P(this.initialAgent), t !== this.#S) return;
		this.#j ||= (this.#te(), !0);
		let n = await this.#I("initial", this.options.config);
		t === this.#S && (await this.#e.connect({
			apiKey: e.apiKey ?? this.options.apiKey,
			model: this.options.model,
			url: e.url,
			callId: e.callId,
			initialSessionConfig: n
		}), t === this.#S && (this.#C = t, this.#_ = [], this.emit("history_updated", this.#_)));
	}
	updateHistory(e) {
		let t;
		t = typeof e == "function" ? e(this.#_) : e, this.#e.resetHistory(this.#_, t);
	}
	sendMessage(e, t = {}) {
		this.#e.sendMessage(e, t);
	}
	addImage(e, { triggerResponse: t = !0 } = {}) {
		this.#e.addImage(e, { triggerResponse: t });
	}
	mute(e) {
		this.#e.mute(e);
	}
	close() {
		this.#C = void 0, this.#S += 1, this.#x = 0, this.#b = void 0, this.#w = void 0, this.#g.clear(), this.#y = {}, this.#a = void 0, this.#q(), this.#i.clear(), this.#e.close();
	}
	sendAudio(e, t = {}) {
		this.#e.sendAudio(e, t);
	}
	interrupt() {
		this.#e.interrupt();
	}
	#re(e) {
		let t = this.#s.get(e);
		if (!t && e.rawItem.type === "hosted_tool_call" && e.agent instanceof z) {
			let n = e.agent, { callId: r } = A(this.#p, n, e.rawItem.name, e.rawItem);
			t = this.#l.get(n)?.get(r);
		}
		if (t !== void 0 && (t.connectionGeneration !== this.#S || t.connectionGeneration !== this.#C)) throw new r("Tool approval belongs to a closed realtime connection.");
		if (!t) return;
		if (e.agent !== t.agent) throw new r(`Tool call ID ${t.callId} approval does not belong to its issuing realtime agent.`);
		if (!("name" in e.rawItem) || e.rawItem.name !== t.rawName) throw new r(`Tool call ID ${t.callId} approval changed its issued realtime tool name.`);
		let n = t.tool ? k(this.#p, t.agent, t.tool, e.rawItem) : A(this.#p, t.agent, t.toolName, e.rawItem);
		if (n.callId !== t.callId || n.fingerprint !== t.fingerprint) throw new r(`Tool call ID ${t.callId} approval does not match its issued realtime invocation.`);
		return t;
	}
	#ie(e) {
		if (e.rawItem.type !== "function_call") return;
		let t = e.rawItem;
		if (typeof t.responseId != "string") return;
		let n = $(t), i = e.agent instanceof z ? e.agent : this.#t, a = this.#o.get(i)?.get(n.callId);
		if (a) {
			if (a.perCallApproval && !this.#s.has(e)) throw new l("Use the per-call MCP approval request from the current session.");
			if (a.connectionGeneration !== this.#S) throw new r(`Tool call ID ${n.callId} approval belongs to a closed realtime connection.`);
			let t = k(this.#p, i, a.tool, n);
			if (n.name !== a.toolCall.name || t.fingerprint !== a.fingerprint) throw new r(`Tool call ID ${n.callId} approval does not match the pending realtime invocation.`);
			return a;
		}
		let s = e.toolName ?? e.rawItem.name, c = i.tools.find((e) => e.type === "function" && e.name === s);
		if (!c) return;
		let u = this.#r?.agent === i ? this.#r : {
			agent: i,
			functionTools: [c],
			handoffs: []
		}, d = {
			...k(this.#p, i, c, n),
			connectionGeneration: this.#S
		};
		return this.#K(i, c, d), {
			toolCall: n,
			tool: c,
			agent: i,
			dispatchSnapshot: u,
			fingerprint: d.fingerprint,
			connectionGeneration: d.connectionGeneration,
			approvalItem: n === e.rawItem ? e : new o(n, e.agent, e.toolName)
		};
	}
	async approve(e, t = { alwaysApprove: !1 }) {
		let n = this.#re(e);
		if (n && n.decisionState !== "pending") return;
		let i = this.#ie(e);
		if (n?.kind === "function" && !i) throw new r(`Tool call ID ${n.callId} no longer has a pending realtime invocation.`);
		let a = i?.approvalItem ?? n?.trustedApprovalItem ?? e;
		this.#p.approveTool(a, t), n?.kind === "function" && (n.decisionState = "decided");
		let o = a.toolName ?? ("name" in a.rawItem ? a.rawItem.name : void 0);
		if (i) this.#B(i.agent, i.toolCall.callId), await this.#Y(i.toolCall, i.tool, i.agent, i.dispatchSnapshot, i.preparedInput);
		else if (a.rawItem.type === "hosted_tool_call") {
			t.alwaysApprove && U.warn("Always approving MCP tools is not supported. Use the allowed tools configuration instead.");
			let e = Ue(a);
			n && (n.decisionState = "sending");
			try {
				this.#e.sendMcpResponse(e, !0);
			} catch (e) {
				throw n && (n.decisionState = "pending"), e;
			}
			n && (n.decisionState = "decided");
		} else throw new r(`Tool ${o ?? "unknown"} not found`);
	}
	async reject(e, t = { alwaysReject: !1 }) {
		let n = this.#re(e);
		if (n && n.decisionState !== "pending") return;
		let i = this.#ie(e);
		if (n?.kind === "function" && !i) throw new r(`Tool call ID ${n.callId} no longer has a pending realtime invocation.`);
		let a = i?.approvalItem ?? n?.trustedApprovalItem ?? e;
		this.#p.rejectTool(a, t), n?.kind === "function" && (n.decisionState = "decided");
		let o = a.toolName ?? ("name" in a.rawItem ? a.rawItem.name : void 0);
		if (i) this.#B(i.agent, i.toolCall.callId), await this.#Y(i.toolCall, i.tool, i.agent, i.dispatchSnapshot, i.preparedInput);
		else if (a.rawItem.type === "hosted_tool_call") {
			t.alwaysReject && U.warn("Always rejecting MCP tools is not supported. Use the allowed tools configuration instead.");
			let e = Ue(a), r = b(this.#p, a.agent, te(a.toolName ?? a.rawItem.name, a.rawItem), a.rawItem);
			n && (n.decisionState = "sending");
			try {
				this.#e.sendMcpResponse(e, !1, r);
			} catch (e) {
				throw n && (n.decisionState = "pending"), e;
			}
			n && (n.decisionState = "decided");
		} else throw new r(`Tool ${o ?? "unknown"} not found`);
	}
}, kt = [
	["threshold", "threshold"],
	["prefix_padding_ms", "prefixPaddingMs/prefix_padding_ms"],
	["silence_duration_ms", "silenceDurationMs/silence_duration_ms"]
];
function At(e) {
	return e.length <= 1 ? e[0] ?? "" : e.length === 2 ? `${e[0]} and ${e[1]}` : `${e.slice(0, -1).join(", ")}, and ${e.at(-1)}`;
}
var jt = class e extends Z {
	constructor(e = {}) {
		super(e);
	}
	static async buildInitialConfig(t, n = {}, r = {}) {
		let i = await Ot.computeInitialSessionConfig(t, n, r), a = new e().buildSessionPayload(i);
		return e.assertSupportedInitialConfigPayload(a), a;
	}
	sendAudio(e, t = {}) {
		throw Error("OpenAIRealtimeSIP does not support sending audio buffers; audio is handled by the SIP call.");
	}
	interrupt(e = !0) {
		this.status === "connected" && (e && this._cancelResponse(), this.sendEvent({ type: "output_audio_buffer.clear" }));
	}
	async connect(e) {
		if (!e.callId) throw new l("OpenAIRealtimeSIP requires `callId` in the connect options.");
		await super.connect(e);
	}
	static assertSupportedInitialConfigPayload(e) {
		let t = e.audio?.input?.turn_detection;
		if (!t || typeof t != "object") return;
		let n = kt.flatMap(([e, n]) => t[e] === void 0 ? [] : [n]);
		if (n.length !== 0) throw new l(`OpenAIRealtimeSIP.buildInitialConfig() does not support SIP turn-detection fields ${At(n)}. The Realtime Calls API rejects these session.audio.input.turn_detection properties for SIP sessions, so remove them before accepting the call.`);
	}
}, Mt = {
	base64ToArrayBuffer: je,
	arrayBufferToBase64: Me,
	getLastTextFromAudioOutputMessage: Ne
};
export { it as DEFAULT_OPENAI_REALTIME_MODEL, J as DEFAULT_OPENAI_REALTIME_SESSION_CONFIG, r as ModelBehaviorError, Y as OpenAIRealtimeBase, jt as OpenAIRealtimeSIP, ut as OpenAIRealtimeWebRTC, Z as OpenAIRealtimeWebSocket, i as OutputGuardrailTripwireTriggered, z as RealtimeAgent, Ot as RealtimeSession, l as UserError, vt as backgroundResult, yt as isBackgroundResult, xe as setSensitiveDataLoggingEnabled, Se as tool, Mt as utils };

