"""YUEWEI MX stock list exclusions verified against the 2026-12-10 CRM catalog."""

import re

from .mexico_factory import SELLER_FINISHED_GROUPS

# Keep a negative list of reviewed model codes so new ERP models are not hidden by a stale allowlist.
_EXCLUDED_MODELS = {
	"NBA4030": frozenset(
		(
			"0052 0054 0057 0063 0064 0070 0140 0141 0208 0282 0355 0357 0513 0597 0598 "
			"0602 0611 0613 0616 0629 0665 0677 0690 0692 0699 0709 0714 0722 0726 0727 "
			"0728 0730 0731 0732 0734 0741 0742 0743 0745 0746 0749 0763 0764 0769 0770 "
			"0771 0778 0783 0785 0786 0787 0788 0789 0790 0791 0797 0798 0800 0803 0805 "
			"0814 0821 0822 0823 0825 0827 0829 0835 0836 0838 0839 0843 0844 0845 0846 "
			"0850 0853 0854 0860 0862 0863 0864 0865 0871 0876 0878 0879 0883 0884 0885 "
			"0921 0922 1001 1025 1060 1082 1085 1086 1087 1091 1107 1132 1139 1141 1146 "
			"1147 1148 1149 1150 1157 1158 1161 1166 1167 1172 1173 1174 1176 1184 1185 "
			"1186 1187 1188 1189 1190 1191 1192 1194 1215 1233 1234 1292 1298 9213"
		).split()
	),
	"NDN4030": frozenset(("1121 1143 1149 1157 1194 1208 1210 1215 1288").split()),
	"NDP4030": frozenset(
		(
			"0294 0298 0299 0339 0355 0356 0360 0362 0416 0513 0514 0522 0555 0598 0620 "
			"0626 0631 0636 0637 0639 0643 0644 0652 0665 0666 0669 0671"
		).split()
	),
	"NWV4030": frozenset(
		("0205 0853 1005 1021 1060 1086 1087 1164 1176 1181 1194 1208 1214 1306 1803 1961 9194").split()
	),
}
_RETIRED_ALTERNA_MATE = "NDM4030"
_SHARED_FINISHED = frozenset(group.split()[0] for group in SELLER_FINISHED_GROUPS)
_MODEL_AND_COLOR = re.compile(r"[0-9]{6}")
_FINISHED_CODE = re.compile(r"N[A-Z]{2}40[23]0[0-9]{6}")


class InventoryMarketScope:
	"""Separate finished stage from ownership; hide only reviewed non-sale models."""

	def __init__(self, catalog):
		self.registered = {series.code for series in catalog}
		self.finished = self.registered | _SHARED_FINISHED
		self.finished_owners = {series.code: series.company for series in catalog}
		self.stage_owners = {}
		for series in catalog:
			for prefix in set(series.stage_prefixes) | {series.code}:
				self.stage_owners.setdefault(prefix, set()).add(series.code)
		self.stage_lengths = sorted({len(p) for p in self.stage_owners}, reverse=True)

	def stock_assignment(self, code, item_group, owner, stage):
		prefix = code[:7]
		if prefix in self.finished and _MODEL_AND_COLOR.fullmatch(code[7:]):
			return self.finished_owners.get(prefix) or owner, "finished_goods"
		# Older 4030 assembly SKUs can belong to the same family's official 4020 group.
		group_code = item_group.partition(" ")[0]
		if (
			not stage
			and _FINISHED_CODE.fullmatch(code)
			and (group_code == prefix or (group_code[:3] == prefix[:3] and group_code in self.finished))
		):
			return self.finished_owners.get(group_code) or owner, "finished_goods"
		return owner, stage

	def hidden_model(self, code):
		if (
			self.registered
			and _RETIRED_ALTERNA_MATE not in self.registered
			and code.startswith("NDM")
			and len(code) == 13
			and code[3:].isdigit()
		):
			return True
		for length in self.stage_lengths:
			owners = self.stage_owners.get(code[:length])
			tail = code[length:]
			if owners and _MODEL_AND_COLOR.fullmatch(tail):
				return all(tail[:4] in _EXCLUDED_MODELS.get(series, ()) for series in owners)
		return False
