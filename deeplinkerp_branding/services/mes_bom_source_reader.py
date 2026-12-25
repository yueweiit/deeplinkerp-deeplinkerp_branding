import json
import socket

import frappe


def read_source(*args):
	try:
		with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
			client.settimeout(30)
			client.connect("/run/erp-mes-bom/source.sock")
			client.sendall(json.dumps(args, ensure_ascii=False).encode() + b"\n")
			with client.makefile("rb") as stream:
				data = stream.read(12 * 1024 * 1024 + 1)
			if len(data) > 12 * 1024 * 1024:
				raise ValueError
			return json.loads(data)
	except (ValueError, OSError):
		frappe.throw(frappe._("MES 暂不可用，未写入 ERP。"))
