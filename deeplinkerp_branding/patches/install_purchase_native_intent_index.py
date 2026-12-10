from deeplinkerp_branding.purchase_reversal_install import install_native_intent_index


def execute():
	# Frappe starts schema patches in a clean transaction before after_migrate hooks.
	install_native_intent_index()
