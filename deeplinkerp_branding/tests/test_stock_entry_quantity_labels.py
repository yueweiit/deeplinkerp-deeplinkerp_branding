"""Verify Stock Entry quantity labels with the branding app alone."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "public/js/stock_entry_quantity_labels.js"


def test_quantity_display_rounds_to_two_decimals_and_preserves_native_edit_precision() -> None:
	javascript = r"""
const assert = require('node:assert/strict');
const quantity = { fieldtype: 'Float', precision: '8' };
let events;
global.frappe = {
  meta: { get_docfield: (doctype, name) => name === 'qty' ? quantity : undefined },
  form: { formatters: { _right: value => value } },
  ui: { form: { on: (doctype, handlers) => { if (doctype === 'Stock Entry') events = handlers; } } },
};
global.get_number_format_info = format => ({
  '#,###.##': {decimal_str: '.', group_sep: ','},
  '#.###,##': {decimal_str: ',', group_sep: '.'},
  '#.###': {decimal_str: '', group_sep: '.'},
})[format];
global.get_number_format = () => '#,###.##';
global.format_number = (integer, format) =>
  String(integer).replace(/\B(?=(\d{3})+(?!\d))/g, get_number_format_info(format).group_sep);
require(SCRIPT);
events.setup();
assert.equal(quantity.precision, '8');
assert.equal(quantity.formatter('1234.50000000', quantity), '1,234.5');
assert.equal(quantity.formatter(1.2500001, quantity), '1.25');
assert.equal(quantity.formatter(1.255, quantity), '1.26');
assert.equal(quantity.formatter(-0.005, quantity), '-0.01');
assert.equal(quantity.formatter(-0.004, quantity), '0');
assert.equal(quantity.formatter('0.00000000', quantity), '0');
assert.equal(quantity.formatter(null, quantity), '');
assert.equal(quantity.formatter(0.000000001, quantity), '0');
assert.equal(quantity.formatter(0.1 * 3, quantity), '0.3');
assert.equal(global.DeepLinkERPStockEntryQuantityLabels.format(1234.255, '#.###,##'), '1.234,26');
const parse = value => +value.replace(',', '.');
const control = { parse, get_number_format: () => '#.###,##', format_for_input: () => 'native' };
quantity.on_make(control);
assert.equal(control.format_for_input(-0.000125), '-0,000125');
assert.equal(control.parse(control.format_for_input(1.2500001)), 1.2500001);
assert.equal(control.parse, parse);
const wholeOnly = {get_number_format: () => '#.###', format_for_input: () => 'native'};
quantity.on_make(wholeOnly);
assert.equal(wholeOnly.format_for_input(1.5), 'native');
""".replace("SCRIPT", json.dumps(str(SCRIPT)))
	result = subprocess.run(["node", "-e", javascript], text=True, capture_output=True)
	assert result.returncode == 0, result.stderr


def test_receipt_labels_restore_when_purpose_changes() -> None:
	javascript = f"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const handlers = [];
global.frappe = {{ui:{{form:{{on:(doctype, events)=>{{if(doctype==='Stock Entry') handlers.push(events)}}}}}}}};
global.__ = text => text;
vm.runInThisContext(fs.readFileSync({json.dumps(str(SCRIPT))}, 'utf8'));
const events = handlers[0];
const original = {{qty:'Qty',transfer_qty:'Issued Qty',actual_qty:'Actual Qty (at source/target)'}};
const grid = {{docfields:Object.entries(original).map(([fieldname,label])=>({{fieldname,label}})),
  update_docfield_property(fieldname,property,value) {{
    assert.equal(property,'label');
    this.docfields.find(field=>field.fieldname===fieldname).label=value;
  }}}};
const frm = {{doc:{{purpose:'Material Receipt',stock_entry_type:'Material Receipt',
    posting_date:'2024-01-01',posting_time:'09:00:00'}},fields_dict:{{items:{{grid}}}}}};
const labels = () => Object.fromEntries(grid.docfields.map(field=>[field.fieldname,field.label]));
events.onload(frm);
assert.deepEqual(labels(),{{qty:'Receipt Quantity',transfer_qty:'入库数量（库存单位）',actual_qty:'Stock Before Receipt'}});
frm.doc.purpose='Material Issue';frm.doc.stock_entry_type='Material Issue';events.purpose(frm);
assert.deepEqual(labels(),original);
frm.doc.purpose='';frm.doc.stock_entry_type='Material Receipt';events.stock_entry_type(frm);
assert.deepEqual(labels(),{{qty:'Receipt Quantity',transfer_qty:'入库数量（库存单位）',actual_qty:'Stock Before Receipt'}});
frm.doc.stock_entry_type='Material Issue';events.stock_entry_type(frm);
assert.deepEqual(labels(),original);
const shared = global.DeepLinkERPStockEntryQuantityLabels;
frm.doc.stock_entry_type='Finished Goods Receipt';shared.refresh(frm,true);
events.refresh(frm);
assert.deepEqual(labels(),{{qty:'Receipt Quantity',transfer_qty:'入库数量（库存单位）',actual_qty:'Stock Before Receipt'}});
frm.doc.stock_entry_type='Material Issue';events.stock_entry_type(frm);
assert.deepEqual(labels(),original);
"""
	result = subprocess.run(["node", "-e", javascript], text=True, capture_output=True)
	assert result.returncode == 0, result.stderr


def test_receipt_uses_preferred_location_only_for_the_current_empty_row() -> None:
	javascript = r"""
const assert = require('node:assert/strict');
const handlers = {};
const row = {item_code:'SKU-1'};
const frm = {doc:{company:'YUEWEI MX',purpose:'Material Receipt',docstatus:0}};
let complete;
global.locals = {'Stock Entry Detail': {row}};
global.frappe = {
  ui:{form:{on:(doctype, events)=> { handlers[doctype] = events; }}},
  model:{can_create:()=>true, set_value:(doctype,name,field,value)=>{ locals[doctype][name][field] = value; }},
  call: options => {
    assert.equal(options.type,'GET');
    assert.deepEqual(options.args,{company:'YUEWEI MX',item_code:'SKU-1'});
    return new Promise(resolve=> { complete = resolve; });
  },
};
require(SCRIPT);
const edit = () => handlers['Stock Entry Detail'].item_code(frm,'Stock Entry Detail','row');
(async()=>{
  let inFlight = edit();
  row.t_warehouse = 'EXPLICIT';
  complete({message:'DEFAULT'});
  await inFlight;
  assert.equal(row.t_warehouse,'EXPLICIT');
  row.t_warehouse = '';
  let explicitWarehouse = false;
  frm._dlp_stock_entry_locations = { hasSelection: () => explicitWarehouse };
  inFlight = edit();
  explicitWarehouse = true;
  complete({message:'PREFERRED-BIN'});
  await inFlight;
  assert.equal(row.t_warehouse,'');
  explicitWarehouse = false;
  inFlight = edit();
  complete({message:'DEFAULT'});
  await inFlight;
  assert.equal(row.t_warehouse,'DEFAULT');
})().catch(error=>{ console.error(error); process.exitCode=1; });
""".replace("SCRIPT", json.dumps(str(SCRIPT)))
	result = subprocess.run(["node", "-e", javascript], text=True, capture_output=True)
	assert result.returncode == 0, result.stderr
