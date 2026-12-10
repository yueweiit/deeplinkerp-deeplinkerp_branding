// Minimal DOM and jQuery stand-ins for the stock view tests: class-based find, attach/detach,
// stored HTML, click handlers and a text-width measurement that only works when the element
// is attached under <body> (a hidden report area measures 0, like the browser).
const CHAR_WIDTH = 8;

class El {
	constructor(classes = [], html = "") {
		this.classes = new Set(classes);
		this.children = [];
		this.parent = null;
		this._html = html;
		this.handlers = {};
		this.hidden = false;
		this.layoutWidth = 0;
	}
	set innerHTML(value) { this._html = value; }
	get innerHTML() { return this._html; }
	get textContent() { return String(this._html).replace(/<[^>]*>/g, ""); }
	get className() { return [...this.classes].join(" "); }
	visible() {
		for (let node = this; node; node = node.parent) {
			if (node.hidden) return false;
			if (node.isBody) return true;
		}
		return false;
	}
	getBoundingClientRect() {
		return { width: this.visible() ? this.textContent.trim().length * CHAR_WIDTH + 10 : 0 };
	}
	// DOM Element.closest: the element itself or an ancestor, or null.
	closest(selector) {
		const name = selector.replace(/^\./, "");
		for (let node = this; node; node = node.parent) if (node.classes.has(name)) return node;
		return null;
	}
	descendants() {
		return this.children.flatMap((child) => [child, ...child.descendants()]);
	}
	append(child) {
		child.detach();
		child.parent = this;
		this.children.push(child);
	}
	detach() {
		if (!this.parent) return;
		this.parent.children = this.parent.children.filter((child) => child !== this);
		this.parent = null;
	}
}

function classesOf(html) {
	const match = /class="([^"]*)"/.exec(html);
	return match ? match[1].split(/\s+/).filter(Boolean) : [];
}

function fromHtml(html) {
	const root = new El(classesOf(html), html);
	// Measurement probes: expose the inner content cell.
	if (html.includes("dt-cell__content") && !root.classes.has("dt-cell__content")) {
		root.append(new El(["dt-cell__content"]));
	}
	if (html.includes("<button")) {
		const button = new El(classesOf(html.slice(html.indexOf("<button"))), "");
		root.append(button);
	}
	return root;
}

function wrap(list) {
	const els = list.filter(Boolean);
	const api = {
		length: els.length,
		find(selector) {
			const name = selector.replace(/^\./, "");
			return wrap(els.flatMap((el) => el.descendants()).filter((el) => el.classes.has(name)));
		},
		remove() { els.forEach((el) => el.detach()); return api; },
		detach() { els.forEach((el) => el.detach()); return api; },
		empty() { els.forEach((el) => { el.children.forEach((child) => (child.parent = null)); el.children = []; }); return api; },
		show() { els.forEach((el) => (el.hidden = false)); return api; },
		addClass(names) { els.forEach((el) => names.split(/\s+/).forEach((n) => el.classes.add(n))); return api; },
		removeClass(names) { els.forEach((el) => names.split(/\s+/).forEach((n) => el.classes.delete(n))); return api; },
		toggleClass(name, on) {
			els.forEach((el) => ((on === undefined ? !el.classes.has(name) : on) ? el.classes.add(name) : el.classes.delete(name)));
			return api;
		},
		hasClass(name) { return els.some((el) => el.classes.has(name)); },
		on(event, selectorOrFn, fn) {
			els.forEach((el) => (el.handlers[event] = typeof selectorOrFn === "function" ? selectorOrFn : fn));
			return api;
		},
		appendTo(target) { const parent = unwrap(target); els.forEach((el) => parent.append(el)); return api; },
		insertBefore(target) {
			const anchor = unwrap(target);
			els.forEach((el) => {
				el.detach();
				const siblings = anchor.parent.children;
				siblings.splice(siblings.indexOf(anchor), 0, el);
				el.parent = anchor.parent;
			});
			return api;
		},
		html(value) {
			if (value === undefined) return els[0]?.innerHTML;
			els.forEach((el) => (el.innerHTML = value));
			return api;
		},
		parent() { return wrap(els.map((el) => el.parent)); },
		next() {
			const el = els[0];
			if (!el?.parent) return wrap([]);
			const siblings = el.parent.children;
			return wrap([siblings[siblings.indexOf(el) + 1]]);
		},
		width() { return els[0] && els[0].visible() ? els[0].layoutWidth : 0; },
		text() { return els.map((el) => el.textContent).join(""); },
		closest(selector) {
			const name = selector.replace(/^\./, "");
			for (let node = els[0]; node; node = node.parent) if (node.classes.has(name)) return wrap([node]);
			return wrap([]);
		},
	};
	els.forEach((el, index) => (api[index] = el));
	return api;
}

function unwrap(target) {
	return target instanceof El ? target : target[0];
}

function createDom() {
	const body = new El(["body"]);
	body.isBody = true;
	const $ = (arg) => {
		if (typeof arg === "string") return wrap([fromHtml(arg)]);
		if (arg instanceof El) return wrap([arg]);
		return arg;
	};
	const document = {
		body,
		createElement(tag) {
			if (tag === "canvas") {
				return { getContext: () => ({ font: "", measureText: (text) => ({ width: String(text).length * CHAR_WIDTH }) }) };
			}
			return new El([tag]);
		},
	};
	const getComputedStyle = () => ({ fontWeight: "400", fontSize: "14px", fontFamily: "Inter" });
	const storage = new Map();
	const localStorage = {
		getItem: (key) => (storage.has(key) ? storage.get(key) : null),
		setItem: (key, value) => storage.set(key, String(value)),
		removeItem: (key) => storage.delete(key),
	};
	return { El, $, wrap, body, document, getComputedStyle, localStorage, CHAR_WIDTH };
}

module.exports = { createDom, El };
