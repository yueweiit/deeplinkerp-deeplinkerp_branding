/* Allocation only references valid offers already on this request. */
function canAssignSuppliers(doc) {
	return !doc.service && !doc.ding_stage && !beforeApproval(doc) && (doc.company || doc.unit) &&
		doc.modified && doc.actions.includes("select_offer") && doc.actions.includes("save_offer") && doc.lines.length &&
		doc.lines.every(l=>l.item_code && l.uom && l.qty > 0 && doc.offers.some(o=>o.line_key===l.key && validOffer(o)));
}
function vendorKey(offer) { return JSON.stringify([offer.supplier,offer.currency]); }

function supplierGroups(picks) {
	const groups = new Map();
	for (const {line, offer} of picks) {
		const key = vendorKey(offer);
		const group = groups.get(key) || {supplier:offer.supplier, currency:offer.currency, total:0, lines:[], rates:new Set()};
		group.total = group.total == null || !(line.qty > 0 && offer.rate > 0) ? null : group.total + line.qty * offer.rate;
		group.lines.push(line);
		group.rates.add(offer.rate);
		groups.set(key, group);
	}
	return groups;
}

function splitPreview(picks, showCount) {
	const groups = supplierGroups(picks);
	if (!groups.size) return "";
	const title = showCount ? t(`预计生成 ${groups.size} 张采购订单`,`Órdenes previstas: ${groups.size}`) :
		t("预计未税合计", "Total neto estimado");
	const split = picks.some(p=>p.line.allocation_key);
	return `<div class="src-facts"><b>${title}</b>${Array.from(groups.values(),g=>{
		const amount = split ? quantitySummary(g.lines) : g.lines.length+t(" 行",g.lines.length===1 ? " partida" : " partidas");
		return `<span>${esc(g.supplier)}${showCount ? " · "+amount : ""}: ${money(g.total,g.currency)}</span>`;
	}).join("")}</div>`;
}
function splitPick(line,offer,qty) {
	return {line:{...line,qty,allocation_key:"split:"+offer.id},offer};
}

function splitAllocation(row) {
	const picks = [];
	let invalid = false, remaining = Number(row.line.qty);
	row.quantities.forEach((value,i)=>{
		if (value==="") return;
		const qty=Number(value);
		if (!(qty>0 && qty<1e12) || Number(qty.toFixed(9))!==qty) {
			invalid=true;
			return;
		}
		remaining=Number((remaining-qty).toFixed(9));
		picks.push(splitPick(row.line,row.offers[i],qty));
	});
	const vendors = new Set(picks.map(p=>p.offer.supplier));
	const error = invalid ? t("请填写正数，最多 9 位小数","Usa cantidades positivas con hasta 9 decimales") :
		vendors.size!==picks.length ? t("同一家供应商只选一个报价","Usa una oferta por proveedor") :
		remaining<0 ? t("超出 ","Exceso: ")+number(-remaining) :
		remaining>0 ? t("待分配 ","Falta: ")+number(remaining) :
		vendors.size<2 ? t("请至少分给两家供应商","Asigna a dos proveedores como mínimo") : "";
	return {picks,remaining,error};
}

function supplierSheet(doc) {
	const vendors = new Map();
	const header = {vendor:""};
	const rows = doc.lines.map(line => {
		const offers = doc.offers.filter(o=>o.line_key===line.key && validOffer(o));
		for (const o of offers) vendors.set(vendorKey(o),o);
		const chosen = offers.find(o=>o.id===line.selected_offer);
		if (chosen && line.use_default_supplier) header.vendor = vendorKey(chosen);
		const quantities = line.splits?.length ? offers.map(o=>line.splits.find(p=>p.offer_id===o.id)?.qty ?? "") : null;
		return {line,offers,quantities,id:line.use_default_supplier ? "" : chosen?.id || ""};
	});
	const current = row => row.quantities ? null : row.offers.find(o=>row.id ? row.id===o.id : vendorKey(o)===header.vendor);
	function payload() {
		const choices = rows.map(row => {
			if (row.quantities) {
				const {picks,error}=splitAllocation(row);
				if (error) throw Error(row.line.item_code+" · "+error);
				return {key:row.line.key,selected:true,splits:picks.map(({line,offer})=>({offer_id:offer.id,qty:line.qty}))};
			}
			const offer = current(row);
			if (!offer) throw Error(t("请为每行选择有效报价","Elige una cotización vigente para cada partida"));
			return {key:row.line.key,offer_id:offer.id,selected:true, use_default:!row.id};
		});
		return {name:doc.name,operation:"select",currency:(current(rows[0]) || rows[0].offers[0]).currency,rows:choices,
			quote_version:String(doc.modified),demand_revision:doc.demand_approval?.revision};
	}
	function assign(indices, vendor) {
		const skipped = [];
		for (const index of indices) {
			const row = rows[index];
			const offer = row.offers.find(o=>vendorKey(o)===vendor);
			if (offer && !row.quantities) row.id = offer.id;
			else skipped.push(index);
		}
		return skipped;
	}
	return {rows,header,vendors,current,payload,assign};
}

function assignSuppliers(desk) {
	const sheet = supplierSheet(desk.doc);
	const {rows,header,current,vendors} = sheet;
	const {form,host,step,find,enable} = bulkPanel(t("选商","Selección de proveedores"));
	const supplier = t("供应商","Proveedor");
	const label = t("默认供应商","Proveedor predeterminado");
	const search = t("搜索编码、物料、型号或颜色","Buscar código, artículo, modelo o color");
	const all = t("全选当前结果","Seleccionar resultados");
	const remaining = t("勾选剩余","Marcar sin asignar");
	const variants = tradeColumns(desk.doc.purchase_type,desk.doc.lines);
	function editor({line,offers,id,quantities},i) {
		if (!quantities) {
			const select = bulkSelect(i,supplier+" "+(i+1),[["",t("跟随默认","Predeterminado")],
				...offers.map(o=>[o.id,o.supplier+" · "+money(o.rate,o.currency,9)])],id);
			const split = new Set(offers.map(o=>o.supplier)).size>1 ?
				button("divide",t("拆分数量","Dividir cantidad"),{key:i}) : "";
			return `<div class="src-assign-choice">${select}${split}</div>`;
		}
		const fields = offers.map((o,j)=>`<div class="src-share">
			<label for="share-${i}-${j}">${esc(o.supplier)}<small>${money(o.rate,o.currency,9)}</small></label>
			<input id="share-${i}-${j}" type="number" min="0" step="any" inputmode="decimal" class="form-control input-xs src-num"
				data-qty-part="${i}:${j}" aria-label="${esc(line.item_code+" · "+o.supplier+" · "+o.currency)}" placeholder="—" value="${esc(String(quantities[j]))}">
			${button("remainder",t("填剩余","Completar"),{key:i+":"+j})}
		</div>`).join("");
		return fields+`<div class="src-assign-choice"><strong data-balance aria-live="polite"></strong>
			${button("divide",t("改回整行选商","Un solo proveedor"),{key:i})}</div>`;
	}
	const lines = rows.map((row,i)=>{
		const {line}=row;
		return `<tr>
		<td><label><input type="checkbox" data-mark="${i}" aria-label="${esc((i+1)+" · "+line.item_code)}">${i+1}</label></td>
		<td>${itemLabel(line,variants)}</td>${variants?.cells(i) || ""}<td class="src-num">${quantity(line)}</td>
		<td data-editor>${editor(row,i)}</td>
		<td class="src-num" data-total></td></tr>`;
	});
	const grid = table(["",variants ? t("物料","Artículo") : t("物料 / 规格","Artículo / especificación"),
		...(variants?.headings || []),{text:t("数量","Cantidad"),numeric:true},
		supplier,{text:t("未税小计","Subtotal neto"),numeric:true}],lines,"src-assign");
	const options = Array.from(vendors,([id,o])=>[id,o.supplier+" · "+o.currency]);
	const apply = t("应用到勾选行","Asignar a marcadas");
	step(`<div class="src-assign-head">
			<input type="search" class="form-control input-sm" data-filter placeholder="${search}" aria-label="${search}">
			<label>${label}${bulkSelect("top",label,[["",t("不设默认","Sin predeterminado")],...options],header.vendor)}</label>
		</div>
		<div class="src-assign-tools">
			<label><input type="checkbox" data-all>${all}</label>
			${button("remaining",remaining)}
			<span data-marked></span>
			${bulkSelect("batch",apply,[["",t("选择供应商","Elegir proveedor")],...options])}
			${button("assign",apply)}
		</div>
		<small data-hint role="status"></small>
		${grid}<div data-split aria-live="polite"></div>`, t("保存选商方案","Guardar selección"),
		()=>desk.write("save_offers",sheet.payload(),form), null, {
			remaining:()=>{
				if (filter.value) {
					filter.value = "";
					filter.oninput();
				}
				markVisible(i=>!rows[i].quantities && !current(rows[i]));
			},
			assign:()=>applyMarked(),
			divide:i=>{
				const row=rows[i];
				row.quantities=row.quantities ? null : row.offers.map(()=>"");
				const cell=boxes[i].closest("tr").querySelector("[data-editor]");
				cell.innerHTML=editor(row,i);
				boxes[i].checked=false;
				updatePrices();
				cell.querySelector("input,select").focus();
			},
			remainder:key=>{
				const [i,j]=key.split(":");
				const row=rows[i];
				const qty=Number((splitAllocation(row).remaining+Number(row.quantities[j])).toFixed(9));
				if (qty<=0) return;
				row.quantities[j]=qty;
				find(`[data-qty-part="${key}"]`).value=qty;
				updatePrices();
			},
		});
	const boxes = [...host.querySelectorAll("[data-mark]")];
	const allBox = find("[data-all]"), batch = find('[data-choice="batch"]');
	const filter = find("[data-filter]"), rest = find('[data-act="remaining"]');
	const hints = find("[data-hint]"), summary = find("[data-split]");
	const defaultHint = t("按住 Shift 可连续勾选。同一行有两家以上有效报价时可拆分数量，批量操作保留已拆分行。",
		"Usa Mayús para marcar un rango. Con dos o más proveedores puedes dividir la cantidad. La asignación por lote respeta el reparto.");
	const terms = rows.map(({line},i)=>bulkMaterial(line,i).toLocaleLowerCase());
	let visible = boxes.map((_,i)=>i), anchor = null;
	const marked = ()=>visible.filter(i=>boxes[i].checked);
	function updateChecks(message=defaultHint) {
		const count = marked().length;
		allBox.disabled = !visible.length;
		allBox.checked = count>0 && count===visible.length;
		allBox.indeterminate = count>0 && count<visible.length;
		find("[data-marked]").textContent = t(`已勾选 ${count} / ${visible.length} 行`,`Marcadas: ${count} / ${visible.length}`);
		find('[data-act="assign"]').disabled = !count || !batch.value;
		hints.textContent = visible.length ? message : t("没有符合条件的明细","Sin coincidencias");
	}
	function markVisible(checked) {
		for (const i of visible) boxes[i].checked = checked(i);
		anchor = null;
		updateChecks();
	}
	function updatePrices() {
		const picks = [];
		let complete=0, unassigned=0;
		for (const [i,row] of rows.entries()) {
			const tr = boxes[i].closest("tr"), total = tr.querySelector("[data-total]");
			if (row.quantities) {
				const result=splitAllocation(row);
				const balance=tr.querySelector("[data-balance]");
				balance.textContent=result.error || t("已分配 ","Asignado: ")+number(row.line.qty);
				balance.className=result.error ? "text-warning" : "text-success";
				for (const [j,btn] of tr.querySelectorAll('[data-act="remainder"]').entries())
					btn.disabled=result.remaining===0 || result.remaining+Number(row.quantities[j])<=0;
				total.innerHTML=row.offers.map((o,j)=>`<div>${row.quantities[j]>0 ? money(o.rate*row.quantities[j],o.currency) : "—"}</div>`).join("");
				if (!result.error) {
					picks.push(...result.picks);
					complete++;
				}
			} else {
				const offer = current(row);
				if (offer) {
					picks.push({line:row.line,offer});
					complete++;
				} else unassigned++;
				tr.querySelector("select").value = row.id;
				total.textContent = offer ? money(offer.rate*row.line.qty,offer.currency) : "—";
			}
		}
		const count = t(`已选商 ${complete} / ${rows.length} 行`,`Asignadas: ${complete} / ${rows.length}`);
		summary.innerHTML = `<b>${count}</b>`+splitPreview(picks,true);
		rest.disabled = unassigned===0;
		rest.textContent = remaining+" ("+unassigned+")";
		enable(complete===rows.length);
		updateChecks();
	}
	function applyMarked() {
		const indices = marked();
		const skipped = new Set(sheet.assign(indices,batch.value));
		markVisible(i=>skipped.has(i));
		batch.value = "";
		updatePrices();
		if (skipped.size) hints.textContent = t(
			`已分配 ${indices.length-skipped.size} 行，仍勾选的 ${skipped.size} 行已拆分或缺少有效报价，保留原选择。`,
			`Asignadas: ${indices.length-skipped.size}. Las ${skipped.size} marcadas conservan su selección por reparto previo o por falta de oferta vigente.`);
	}
	filter.oninput = ()=>{
		const words = filter.value.trim().toLocaleLowerCase().split(/\s+/);
		visible = [];
		boxes.forEach((box,i)=>{
			const match = words.every(w=>terms[i].includes(w));
			box.closest("tr").hidden = !match;
			box.checked = false;
			if (match) visible.push(i);
		});
		anchor = null;
		updateChecks();
	};
	host.addEventListener("click",({target,shiftKey})=>{
		if (target.dataset.mark==null) return;
		const index = Number(target.dataset.mark);
		if (shiftKey && anchor!=null) {
			for (const i of visible) if (i>=Math.min(anchor,index) && i<=Math.max(anchor,index)) boxes[i].checked = target.checked;
		}
		anchor = index;
		updateChecks();
	});
	host.oninput = ({target})=>{
		if (!target.dataset.qtyPart) return;
		const [i,j]=target.dataset.qtyPart.split(":");
		rows[i].quantities[j]=target.validity.badInput ? NaN : target.value;
		updatePrices();
	};
	host.onchange = ({target}) => {
		if (target===allBox) return markVisible(()=>target.checked);
		if (target===batch) return updateChecks();
		const index = target.dataset.choice;
		if (index==null) return;
		if (index==="top") header.vendor = target.value;
		else rows[index].id = target.value;
		updatePrices();
	};
	updatePrices();
}
