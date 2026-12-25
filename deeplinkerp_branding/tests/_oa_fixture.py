"""Synthetic approval shared by the site and standalone test runners."""

from datetime import UTC, datetime


def approval(**values):
	return dict(
		corp_id="corp",
		process_instance_id="instance-1",
		business_id="20260101001",
		process_code="PROC-0DC5DE17-A29A-497C-8A1F-1324298A04AA",
		status="COMPLETED",
		result="agree",
		create_time=datetime(2026, 1, 1, tzinfo=UTC),
		originator_user_id="u1",
		originator_user_name="Alice",
		form_component_values=[
			{"name": n, "value": v}
			for n, v in (
				("申请类型Tipo de trámite", "付款申请Solicitud de pago"),
				("执行地区Región de ejecución", "中国"),
				("金额importe", "100.00"),
				("币种Moneda", "人民币"),
				("事项说明Explicación de asuntos", "Office"),
				("收款人beneficiario", "Vendor"),
				("付款日期Fecha de pago", "2026-01-09"),
			)
		],
		**values,
	)
