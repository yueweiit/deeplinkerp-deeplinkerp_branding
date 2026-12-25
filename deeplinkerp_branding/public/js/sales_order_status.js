(function (root, factory) {
	const api = factory(root);
	if (typeof module === "object" && module.exports) module.exports = api;
	root.DeepLinkERPSalesStatus = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function (root) {
	"use strict";
	const financialGroups = {
		pending: ["Pending Deposit Confirmation", "Deposit Confirmation Processing"],
		approved: [
			"Pending Production",
			"Pending Final Payment",
			"Deliverable",
			"Partially Delivered",
			"Completed",
		],
		rejected: ["Rejected"],
	};
	const financialLabels = { pending: "待财务审核", approved: "财务已放行", rejected: "已驳回" };
	const statusLabels = {
		"Pending Confirmation": "待确认",
		"Pending Deposit Confirmation": "待财务放行",
		"Deposit Confirmation Processing": "CRM/MES 同步中",
		"Pending Production": "生产已放行",
		"Pending Final Payment": "待尾款确认",
		Deliverable: "可发货",
		"Partially Delivered": "部分发货",
		Completed: "已完成",
		Rejected: "已驳回",
		Cancelled: "已取消",
		Closed: "已关闭",
	};
	const orderStatusLabels = {
		Draft: "草稿",
		"To Deliver and Bill": "待交付及开票",
		"To Bill": "待开票",
		"To Deliver": "待交付",
		Completed: "已完成",
		Cancelled: "已取消",
		Closed: "已关闭",
		"On Hold": "已暂停",
	};
	const processTones = {
		"Pending Confirmation": "warning",
		"Pending Deposit Confirmation": "warning",
		"Deposit Confirmation Processing": "info",
		"Pending Production": "info",
		"Pending Final Payment": "warning",
		Deliverable: "success",
		"Partially Delivered": "info",
		Completed: "success",
		Rejected: "danger",
		Cancelled: "muted",
		Closed: "muted",
	};
	const orderTones = {
		Draft: "muted",
		"To Deliver and Bill": "info",
		"To Bill": "info",
		"To Deliver": "info",
		Completed: "success",
		Cancelled: "muted",
		Closed: "muted",
		"On Hold": "warning",
	};
	const financialTones = { pending: "warning", approved: "success", rejected: "danger" };
	const TERMINAL = ["Draft", "Cancelled", "Closed", "On Hold", "Completed"];
	const DUE_SOON_DAYS = 3;
	const spanish = {
		待我处理: "Pendientes para mí",
		待处理: "Pendiente",
		进行中: "En curso",
		已出库待付款: "Enviado · pago pendiente",
		已出库待核对: "Enviado · por verificar",
		出库时间: "Fecha y hora de salida",
		已完成: "Completado",
		出库来源: "Origen de salida",
		"出库进度暂时无法核对，请刷新重试。":
			"No se pudo verificar la salida. Actualiza la página.",
		"待付款表示系统尚无足额结清记录。": "El sistema aún no registra la liquidación total.",
		测试归档: "Pruebas archivadas",
		测试单已归档: "Prueba archivada",
		历史已完成: "Cierre histórico",
		"业务确认已完成，出库记录不全，收款另核。":
			"Cierre confirmado por el negocio. Salidas incompletas; verificar el cobro por separado.",
		"CRM 已取消·待核": "CRM canceló · verificar",
		部分发货: "Envío parcial",
		生产中: "En producción",
		部分完工: "Avance parcial",
		已完工待出库: "Listo para enviar",
		已报工待入库: "Pendiente de entrada",
		部分报工: "Reporte parcial",
		成品入库: "Entrada de terminados",
		组装报工: "Ensamble reportado",
		已出库数量: "Cantidad enviada",
		补录时间: "Fecha de registro posterior",
		补录: "Registro",
		履约进度: "Avance del pedido",
		件: "pzas.",
		"仅确认已放行，未核实报工或出库。":
			"Solo se confirmó la autorización; falta verificar la producción o la salida.",
		"已有生产记录，尚未核实成品入库。":
			"Hay actividad de producción, sin entrada de terminados verificada.",
		"测试单仅从进行中移出，不影响库存和原始凭证。":
			"Las pruebas se excluyen de En curso sin modificar existencias ni comprobantes.",
	};
	function worklistLabel(text) {
		const lang =
			root.frappe?.boot?.lang || root.frappe?.lang || root.document?.documentElement?.lang;
		return (/^es\b/i.test(lang || "") && spanish[text]) || root.__?.(text) || text;
	}

	const financialGroup = (value) =>
		Object.keys(financialGroups).find((group) => financialGroups[group].includes(value));
	const financialLabel = (value) => financialLabels[financialGroup(value)] || "—";
	const financialTone = (value) => financialTones[financialGroup(value)] || "muted";
	const productionLabels = {
		started: "生产中",
		partial: "部分完工",
		received: "已完工待出库",
		report_partial: "部分报工",
		reported: "已报工待入库",
	};

	function progressText(doc) {
		if (
			!doc.dlp_posted_shipment &&
			!doc.dlp_review &&
			doc.docstatus === 1 &&
			!Number(doc.per_delivered) &&
			doc.custom_process_status === "Pending Production"
		) {
			if (!doc.dlp_production) return worklistLabel("仅确认已放行，未核实报工或出库。");
			if (doc.dlp_production === "started")
				return worklistLabel("已有生产记录，尚未核实成品入库。");
		}
		const parts = [];
		if (doc.dlp_review === "historical")
			parts.push(worklistLabel("业务确认已完成，出库记录不全，收款另核。"));
		const qty = (value) => Number(value).toLocaleString("en-US", { maximumFractionDigits: 6 });
		if (doc.dlp_shipped_qty && doc.dlp_order_qty)
			parts.push(
				worklistLabel("已出库数量") +
					" " +
					qty(doc.dlp_shipped_qty) +
					" / " +
					qty(doc.dlp_order_qty)
			);
		if (doc.dlp_target_qty) {
			for (const [label, value] of [
				["成品入库", doc.dlp_finished_qty],
				["组装报工", doc.dlp_reported_qty],
			]) {
				const unit =
					doc.dlp_stock_unit === "pieza" ? worklistLabel("件") : doc.dlp_stock_unit;
				if (value)
					parts.push(
						worklistLabel(label) +
							" " +
							qty(value) +
							" / " +
							qty(doc.dlp_target_qty) +
							" " +
							unit
					);
			}
		}
		return parts.join(" · ");
	}

	function businessState(doc) {
		if (doc.status === "Cancelled" && doc.custom_process_status === "Rejected")
			return { label: "已驳回", tone: "danger" };
		const native = {
			label: orderStatusLabels[doc.status] || doc.status || "—",
			tone: orderTones[doc.status] || "muted",
		};
		if (doc.docstatus === 2) return { label: "已取消", tone: "muted" };
		if (doc.docstatus === 0) return { label: "草稿", tone: "muted" };
		if (doc.dlp_posted_shipment === "full" && doc.dlp_settlement) {
			if (doc.dlp_settlement === "complete")
				return { label: worklistLabel("已完成"), tone: "success" };
			return {
				label: worklistLabel(
					doc.dlp_settlement === "pending" ? "已出库待付款" : "已出库待核对"
				),
				tone: "warning",
			};
		}
		if (doc.dlp_posted_shipment === "full") return { label: "已发货", tone: "success" };
		if (doc.dlp_review === "historical")
			return { label: worklistLabel("历史已完成"), tone: "muted" };
		if (doc.dlp_posted_shipment === "partial" && Number(doc.per_delivered) >= 100)
			return { label: doc.dlp_supplier_delivery ? "已交付" : "已发货", tone: "success" };
		if (["partial", "partial_returned"].includes(doc.dlp_posted_shipment))
			return { label: worklistLabel("部分发货"), tone: "info" };
		if (doc.dlp_posted_shipment === "returned")
			return { label: "已发货 · 有退货", tone: "warning" };
		const legacyHold =
			doc.status === "On Hold" &&
			Number(doc.custom_delegated_fulfilment) === 1 &&
			[0, "0", false].includes(doc.custom_factory_residual);
		if (TERMINAL.includes(doc.status) && !legacyHold) return native;
		if (doc.custom_process_status === "Rejected") return { label: "已驳回", tone: "danger" };
		// ERPNext updates this percentage from posted fulfillment, including reversals.
		const delivered = Number(doc.per_delivered);
		if (Number.isFinite(delivered)) {
			const direct =
				doc.dlp_supplier_delivery ??
				(doc.items?.length && doc.items.every((row) => "delivered_by_supplier" in row)
					? doc.items.some((row) => Number(row.delivered_by_supplier) === 1)
					: undefined);
			if (delivered >= 100)
				return { label: direct === false ? "已发货" : "已交付", tone: "success" };
			if (delivered > 0)
				return { label: direct === false ? "部分发货" : "部分交付", tone: "info" };
		}
		if (doc.dlp_review === "test")
			return { label: worklistLabel("测试单已归档"), tone: "muted" };
		if (doc.dlp_review === "cancelled")
			return { label: worklistLabel("CRM 已取消·待核"), tone: "warning" };
		if (
			doc.custom_process_status === "Pending Production" &&
			productionLabels[doc.dlp_production]
		)
			return {
				label: worklistLabel(productionLabels[doc.dlp_production]),
				tone: doc.dlp_production === "received" ? "success" : "info",
			};
		if (
			["Partially Delivered", "Completed"].includes(doc.custom_process_status) ||
			!statusLabels[doc.custom_process_status]
		)
			return native;
		return {
			label: statusLabels[doc.custom_process_status],
			tone: processTones[doc.custom_process_status] || "info",
		};
	}

	function today() {
		return root.frappe?.datetime?.get_today?.() || new Date().toISOString().slice(0, 10);
	}

	function daysUntil(date, from = today()) {
		const target = Date.parse(`${String(date || "").slice(0, 10)}T00:00:00Z`),
			start = Date.parse(`${String(from || "").slice(0, 10)}T00:00:00Z`);
		return Number.isFinite(target) && Number.isFinite(start)
			? Math.round((target - start) / 86400000)
			: null;
	}

	function awaitingDelivery(doc) {
		if (doc.dlp_posted_shipment === "full" || doc.dlp_review) return false;
		return (
			doc.docstatus !== 2 &&
			!TERMINAL.includes(doc.status) &&
			!(Number(doc.per_delivered) >= 100) &&
			doc.custom_process_status !== "Rejected"
		);
	}

	// Only open orders are flagged; a finished order's past date is history, not a warning.
	function deliveryHint(doc, from = today(), translate = (text) => text) {
		return doc.delivery_date && awaitingDelivery(doc)
			? dateHint(doc.delivery_date, from, translate)
			: null;
	}

	function dateHint(date, from = today(), translate = (text) => text) {
		const days = daysUntil(date, from);
		if (days === null || days > DUE_SOON_DAYS) return null;
		if (days < 0)
			return {
				tone: "danger",
				days,
				label: translate("逾期 {0} 天").replace("{0}", -days),
				short: translate("逾期{0}天").replace("{0}", -days),
			};
		if (days === 0)
			return {
				tone: "warning",
				days,
				label: translate("今天到期"),
				short: translate("今天"),
			};
		return {
			tone: "warning",
			days,
			label: translate("{0} 天后到期").replace("{0}", days),
			short: translate("{0}天后").replace("{0}", days),
		};
	}

	return {
		worklistLabel,
		progressText,
		financialGroups,
		financialLabels,
		statusLabels,
		orderStatusLabels,
		financialGroup,
		financialLabel,
		financialTone,
		businessState,
		daysUntil,
		deliveryHint,
		dateHint,
		awaitingDelivery,
		today,
		DUE_SOON_DAYS,
	};
});
