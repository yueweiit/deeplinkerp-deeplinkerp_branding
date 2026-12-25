"""Unified inventory detail client rendering and safety tests."""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SHARED_JS = ROOT / "deeplinkerp_branding/public/js/inventory_detail.bundle.js"
SHARED_CSS = ROOT / "deeplinkerp_branding/public/css/inventory_detail.bundle.css"
MODULE_ROOT = ROOT / "deeplinkerp_branding/deeplinkerp_branding"
FRAPPE_SPEC = importlib.util.find_spec("frappe")
FRAPPE_APP_ROOT = (
	Path(FRAPPE_SPEC.origin).resolve().parents[1]
	if FRAPPE_SPEC and FRAPPE_SPEC.origin
	else ROOT.parent / "frappe"
)


def run_js(body: str) -> dict:
	source = f"const inventory=require({json.dumps(str(SHARED_JS))});\n{body}"
	result = subprocess.run(["node", "-e", source], text=True, capture_output=True)
	assert result.returncode == 0, result.stderr
	return json.loads(result.stdout)


NATIVE_AUTOCOMPLETE_SETUP = f"""
const fs=require('fs');
const controls={json.dumps(str(FRAPPE_APP_ROOT / "frappe/public/js/frappe/form/controls"))};
const Awesomplete=require({json.dumps(str(FRAPPE_APP_ROOT / "node_modules/awesomplete/awesomplete.js"))});
global.__=text=>text;global.cstr=value=>String(value??'');
global.frappe={{ui:{{form:{{}}}},run_serially:async tasks=>{{for(const task of tasks)await task();}}}};
new Function('frappe',fs.readFileSync(controls+'/base_control.js','utf8'))(frappe);
frappe.ui.form.ControlData=class extends frappe.ui.form.Control {{
 get_status(){{return 'Write';}}
 set_input(value){{this.value=value;this.$input.val(this.format_for_input(value));}}
}};
new Function('frappe','Awesomplete','__','cstr',
 fs.readFileSync(controls+'/autocomplete.js','utf8').replace(/^import Awesomplete[^\\n]+\\n/,''))
 (frappe,Awesomplete,__,cstr);
new Function('Awesomplete',fs.readFileSync(controls+'/link.js','utf8')
 .match(/Awesomplete.prototype.get_item = function \\(value\\) \\{{[\\s\\S]*?\\n\\t\\}};/)[0])(Awesomplete);
function nativeAutocomplete(df){{
 const control=Object.assign(Object.create(frappe.ui.form.ControlAutocomplete.prototype),{{df,doc:{{[df.fieldname]:''}},
  $input:{{value:'',val(value){{if(value===undefined)return this.value;this.value=value;return this;}}}},
  awesomplete:{{_list:[],set list(values){{this._list=values;}},get_item:Awesomplete.prototype.get_item}}
 }});
 control.set_data(df.options||[]);
 control.refresh=()=>{{throw Error('updating autocomplete choices must not refresh the input');}};
 return control;
}}
"""


@pytest.mark.parametrize("category", ["material", "semi_finished", "finished_goods", "mold"])
def test_product_series_filter_searches_native_labels_and_keeps_formal_item_group_values(
	category: str,
) -> None:
	result = run_js(
		NATIVE_AUTOCOMPLETE_SETUP
		+ f"""
(async()=>{{
 const fields={{}},requests=[];
 const page=Object.assign(Object.create(inventory.InventoryDetailPage.prototype),{{
  config:{{category:{json.dumps(category)}}},isMaterial:false,allCompanies:true,
  page:{{add_field(df){{return fields[df.fieldname]=df.fieldtype==='Autocomplete'?nativeAutocomplete(df):
   {{df,value:df.default??'',get_value(){{return this.value;}},async set_value(value){{this.value=value;}}}};}},
   set_primary_action(){{}},add_inner_button(){{}}}},
  async refresh(reset){{requests.push({{reset,filters:this.filters()}});}}
 }});
 page.makeFilters();fields.company.value='YUEWEI MX';
 const names=['NBA Rainbow 亮甲','NWV Waveshell 薇武士','NWV1010 薇武士/注塑'];
 page.setItemGroupOptions(names);
 const field=fields.item_group,settings=field.get_awesomplete_settings();
 const searches=Object.fromEntries(['亮甲','薇武士','Rainbow','Waveshell'].map(term=>
  [term,field.get_data().filter(item=>settings.filter.call(field.awesomplete,item,term)).map(item=>item.value)]));
 await field.set_value(names[1]);page.setItemGroupOptions([...names]);
 const selected=field.get_value();
 await field.set_value('');
 console.log(JSON.stringify({{type:field.df.fieldtype,label:field.df.label,searches,selected,cleared:field.get_value(),requests}}));
}})();
"""
	)
	assert result["type"] == "Autocomplete"
	assert result["label"] == ("物料组" if category == "material" else "产品")
	assert result["searches"] == {
		"亮甲": ["NBA Rainbow 亮甲"],
		"薇武士": ["NWV Waveshell 薇武士", "NWV1010 薇武士/注塑"],
		"Rainbow": ["NBA Rainbow 亮甲"],
		"Waveshell": ["NWV Waveshell 薇武士"],
	}
	assert result["selected"] == "NWV Waveshell 薇武士"
	assert result["cleared"] == ""
	assert len(result["requests"]) == 2
	assert result["requests"][0] == {
		"reset": True,
		"filters": {
			"company": "YUEWEI MX",
			"item_group": "NWV Waveshell 薇武士",
			"only_with_stock": 0,
			"all_companies": 1,
		},
	}
	assert "item_group" not in result["requests"][1]["filters"]


def test_product_series_choices_preserve_input_and_selection_without_change_callbacks() -> None:
	result = run_js(
		NATIVE_AUTOCOMPLETE_SETUP
		+ """
(async()=>{
 let changes=0;
 const field=nativeAutocomplete({fieldname:'item_group',options:[],change(){changes++;}});
 const page=Object.assign(Object.create(inventory.InventoryDetailPage.prototype),{fields:{item_group:field}});
 const names=['NBA Rainbow 亮甲','NWV Waveshell 薇武士'];
 page.setItemGroupOptions(names);await field.set_value(names[1]);
 field.$input.val('亮甲');page.setItemGroupOptions([...names,names[0]]);
 const typed=field.$input.val();
 field.$input.val(names[1]);page.setItemGroupOptions([]);
 console.log(JSON.stringify({typed,selected:field.get_value(),model:field.doc.item_group,changes,options:field.get_data()}));
})();
"""
	)
	assert result == {
		"typed": "亮甲",
		"selected": "NWV Waveshell 薇武士",
		"model": "NWV Waveshell 薇武士",
		"changes": 1,
		"options": [],
	}


def test_active_product_option_submits_code_and_detects_a_retired_selection() -> None:
	result = run_js(
		NATIVE_AUTOCOMPLETE_SETUP
		+ """
(async()=>{
 const field=nativeAutocomplete({fieldname:'item_group',options:[]});
 const page=Object.assign(Object.create(inventory.InventoryDetailPage.prototype),{
  company:'YUEWEI MX',config:{category:'finished_goods',quickLookup:true},
  fields:{item_group:field,company:{get_value:()=>'YUEWEI MX'}}
 });
 const star={value:'NBB4030',label:'Rainbow 2.0 star · 亮甲星环'};
 const alternative={value:'NBA4030',label:'Rainbow 2.0 · 亮甲'};
 page.setItemGroupOptions([], [star,alternative]);await field.set_value(star.value);
 const filters=page.filters(),label=field.$input.val();
 const clear=page.setItemGroupOptions([], [alternative]);
 if(clear) await field.set_value('');
 console.log(JSON.stringify({filters,label,clear,newValue:field.get_value()}));
})();
"""
	)
	assert result == {
		"filters": {
			"company": "YUEWEI MX",
			"quick_lookup": 1,
			"product_code": "NBB4030",
			"bom_usage_scope": "company",
		},
		"label": "Rainbow 2.0 star · 亮甲星环",
		"clear": True,
		"newValue": "",
	}


@pytest.mark.parametrize("category", ("material", "finished_goods"))
def test_linked_model_uses_committed_value_and_clears_only_when_product_has_no_match(category) -> None:
	result = run_js(
		NATIVE_AUTOCOMPLETE_SETUP
		+ f"const category={json.dumps(category)};\n"
		+ """
(async()=>{
 const changes=[],searches=[],fields={};
 const material=category==='material', productKey=material?'product_name':'product_code';
 const page=Object.assign(Object.create(inventory.InventoryDetailPage.prototype),{
  company:'YUEWEI MX',config:{category,quickLookup:true},requestId:0,
  page:{add_field(df){return fields[df.fieldname]=df.fieldtype==='Autocomplete'?nativeAutocomplete(df):
   {df,value:df.default??'',get_value(){return this.value;},async set_value(value){this.value=value;}};},
   set_primary_action(){},add_inner_button(){}},
  async refresh(reset){changes.push({reset,filters:this.filters()});},
  async searchChoices(field,scope,txt,value){searches.push({field,scope,txt,value});
    if (scope[productKey]==='C') {
      // A product lookup cannot drop the selected business warehouse.
      if (material) await fields.item_group.set_value('Other group');
      return [];
    }
    return [{label:value,value}];}
 });
 page.makeFilters();page.company='YUEWEI MX';
 page.unit=fields.business_unit.value='BUMX004';
 page.warehouse=fields.warehouse.value='Business warehouse';
 const products=['A','B','C'].map(value=>({label:'Product '+value,value}));
 const product=material?fields.product_name:fields.item_group;
 if (material) {
   page.setItemGroupOptions(['Initial group','Other group']);
   product.set_data(products);
   await fields.item_group.set_value('Initial group');
 } else page.setItemGroupOptions([],products);
 await product.set_value('A');
 fields.model.set_data([{value:'HR X6D 5G',label:'HR X6D 5G'}]);
 await fields.model.set_value('HR X6D 5G');
 fields.model.$input.val('X6');
 const whileTyping=page.filters().model;
 await product.set_value('B');
 const compatible=page.filters().model;
 await product.set_value('C');
 console.log(JSON.stringify({whileTyping,compatible,changes,searches,model:fields.model.get_model_value()}));
})();
"""
	)
	assert result["whileTyping"] == result["compatible"] == "HR X6D 5G"
	assert result["model"] == ""
	product_key = "product_name" if category == "material" else "product_code"
	assert [(request["scope"][product_key], request["value"]) for request in result["searches"]] == [
		("B", "HR X6D 5G"),
		("C", "HR X6D 5G"),
	]
	assert result["changes"][-1]["filters"][product_key] == "C"
	assert all(
		request["scope"]["warehouse"] == "Business warehouse"
		and request["scope"]["business_unit"] == "BUMX004"
		for request in result["searches"]
	)
	assert result["changes"][-1]["filters"]["warehouse"] == "Business warehouse"
	if category == "material":
		assert all("item_group" not in request["scope"] for request in result["searches"])
		assert result["changes"][-1]["filters"]["item_group"] == "Other group"
	assert "model" not in result["changes"][-1]["filters"]


def test_flat_inventory_keeps_warehouse_when_location_is_missing() -> None:
	result = run_js("""
const table=inventory.flatStockTable('库存明细',true);
const html=inventory.renderFlatStockRows([
 {item_code:'A', warehouse:'RAW',display_warehouse:'<ALMACEN IML>',warehouse_location:'',actual_qty:0},
 {item_code:'B', warehouse:'LEAF',display_warehouse:'Finished',warehouse_location:'T-02-B01',actual_qty:10}
],new Set(),'finished_goods',{showSelection:true});
console.log(JSON.stringify({table,html}));
""")
	assert result["table"].index(">仓库<") < result["table"].index(">库位<")
	assert 'class="id-warehouse">&lt;ALMACEN IML&gt;</td>' in result["html"]
	assert "<td>—</td>" in result["html"]
	assert "<td>T-02-B01</td>" in result["html"]


def test_all_inventory_pages_prefer_user_default_without_changing_global_default() -> None:
	result = run_js("""
const allowed = new Set(['YUEWEI MX', 'Other Company']);
const queries = [];
global.frappe = {
  defaults:{get_default:()=>"Other Company"},
  call:async({method,args})=>{
    queries.push({method,category:args.category});
    const name=frappe.defaults.get_default("company");
    return {message:{company:allowed.has(name)?name:""}};
  },
  msgprint(){},
};
(async()=>{
const results = [];
let last;
for (const isMaterialCategory of [true, false]) {
  const fields = {};
  const page = {
    add_field(df) {
      fields[df.fieldname] = {df, value:df.default ?? '', get_value(){return this.value;},
        set_value(value){this.value=value;}, refresh(){}};
      return fields[df.fieldname];
    },
    set_primary_action(){}, add_inner_button(){},
  };
  const view = {isMaterial:false, config:{category:isMaterialCategory?'material':'finished_goods'}, page, $root:{find:()=>({text(){}})}, refresh(){this.requested=this.fields.company.get_value()}};
  inventory.InventoryDetailPage.prototype.makeFilters.call(view);
  last = view;
  await inventory.InventoryDetailPage.prototype.initializeDefaultCompany.call(view);
  view.fields.keyword.set_value('test');
  await inventory.InventoryDetailPage.prototype.clearFilters.call(view);
  results.push({company:view.company, field:fields.company.get_value(),
    warehouseCompany:fields.warehouse.df.get_query().filters.company,
    warehouseGroupRestriction:fields.warehouse.df.get_query().filters.is_group ?? null,
    keyword:fields.keyword.get_value(),requested:view.requested});
}
allowed.delete('YUEWEI MX');
await inventory.InventoryDetailPage.prototype.initializeDefaultCompany.call(last);
const fallback = last.fields.company.get_value();
allowed.clear();
await inventory.InventoryDetailPage.prototype.initializeDefaultCompany.call(last);
const empty = last.fields.company.get_value();
console.log(JSON.stringify({results, fallback, empty, queries, globalDefault:frappe.defaults.get_default('company')}));
})();
""")
	assert result == {
		"results": [
			{
				"company": "Other Company",
				"field": "Other Company",
				"warehouseCompany": "Other Company",
				"warehouseGroupRestriction": None,
				"keyword": "",
				"requested": "Other Company",
			},
			{
				"company": "Other Company",
				"field": "Other Company",
				"warehouseCompany": "Other Company",
				"warehouseGroupRestriction": None,
				"keyword": "",
				"requested": "Other Company",
			},
		],
		"fallback": "Other Company",
		"empty": "",
		"queries": [
			{
				"method": "deeplinkerp_branding.services.inventory_page_defaults.get_defaults",
				"category": category,
			}
			for category in ["material", "finished_goods", "finished_goods", "finished_goods"]
		],
		"globalDefault": "Other Company",
	}


def test_clear_filters_waits_for_field_callbacks_and_refreshes_once() -> None:
	result = run_js("""
const prototype=inventory.InventoryDetailPage.prototype;
let calls=0, callbacks=0, active=0, last;
const page=Object.assign(Object.create(prototype),{
 companyChangePending:false,suppressFilterChanges:false,pageLength:1,
 fields:Object.fromEntries(['company','keyword','warehouse','page_length','only_with_stock'].map(key=>[key,{
   value:key==='company'?'C1':'old',async set_value(value){this.value=value;active++;
     await Promise.resolve();if(!page.suppressFilterChanges)callbacks++;active--;
   }
 }])),
 async refresh(reset){calls++;last={reset,active,keyword:this.fields.keyword.value,
   pageLength:this.fields.page_length.value,onlyStock:this.fields.only_with_stock.value}}
});
(async()=>{await page.clearFilters();console.log(JSON.stringify({calls,callbacks,...last}));})();
""")
	assert result == {
		"calls": 1,
		"callbacks": 0,
		"reset": True,
		"active": 0,
		"keyword": "",
		"pageLength": 200,
		"onlyStock": 0,
	}


@pytest.mark.parametrize(
	"category,company,positive",
	[
		("material", "YUEWEI MX", True),
		("semi_finished", "YUEWEI MX", True),
		("finished_goods", "YUEWEI MX", False),
		("mold", "YUEWEI MX", False),
		("material", "Other", False),
	],
)
def test_stock_filter_on_open_opt_out_and_reset(category, company, positive):
	result = run_js(f"""
const company={json.dumps(company)};
global.frappe={{defaults:{{get_default:()=>company}},call:async()=>({{message:{{company}}}})}};
const page=Object.assign(Object.create(inventory.InventoryDetailPage.prototype),{{
 config:{{category:{json.dumps(category)}}},allCompanies:true,
 page:{{add_field(df){{return {{value:df.default??'',get_value(){{return this.value}},
   async set_value(v){{this.value=v}}}}}},set_primary_action(){{}},add_inner_button(){{}}}},
 async refresh(){{}}
}});
(async()=>{{page.makeFilters();await page.initializeDefaultCompany();const opened=page.filters();
 await page.fields.only_with_stock.set_value(1);const withStock=page.filters();
 await page.clearFilters();console.log(JSON.stringify([opened,withStock,page.filters()]));}})();
""")
	base = {"company": company, "all_companies": 1, "only_with_stock": 0}
	with_stock = {**base, "only_with_stock": 1}
	if positive:
		with_stock["positive_qty_only"] = 1
	assert result == [base, with_stock, base]


def test_moldes_inventory_stage_follows_category_company_and_reset():
	result = run_js("""
global.__=v=>v;
const getPage=async category=>{
 const page=Object.assign(Object.create(inventory.InventoryDetailPage.prototype),{
  config:{category,quickLookup:true},allCompanies:false,
  page:{add_field(df){return {df,value:df.default??'',get_value(){return this.value},
    async set_value(value){this.value=value}}},set_primary_action(){},add_inner_button(){}},
  async refresh(){}
 });
 page.makeFilters();
 const choose=(unit,company)=>{
   page.unit=page.fields.business_unit.value=unit;
   page.warehouse=page.fields.warehouse.value="Warehouse "+unit;
   page.company=company;
 };
 choose("BUMX003","YW MOLDES");
 const field=page.fields.stock_stage;
 if(!field) return null;
 const stages=field.df.options.map(o=>o.value);
 await field.set_value("review");
 const included=page.choiceScope().stock_stage;
 choose("BUMX004","YUEWEI MX");
 const ignored=page.filters().stock_stage;
 choose("BUMX003","YW MOLDES");
 await page.clearFilters();
 return [stages,included,ignored,page.filters().stock_stage];
};
Promise.all(["semi_finished","finished_goods","material","mold"].map(getPage)).then(r=>console.log(JSON.stringify(r)));
""")
	assert result == [
		[["", "paint", "components", "review"], "review", None, None],
		[["", "review"], "review", None, None],
		None,
		None,
	]


def test_reversal_stage_blocks_existing_inventory_movement_without_losing_selection():
	result = run_js("""
const group={item_code:'I',warehouse:'W',reversal:{stage:'failed'},locations:[{}]};
const key=inventory.selectionKey(group),selected=new Map([[key,{item_code:'I',source_warehouse:'W'}]]);
const next=inventory.updateCurrentPageSelection([group],selected,true);
const html=inventory.renderMaterialRows([group],new Set([key]));
const button={length:1,text(){},prop(k,v){this[k]=v;},attr(){}};
inventory.InventoryDetailPage.prototype.updateMovementButton.call({$movementButton:button,selected:next,canCreateStockEntry:true});
console.log(JSON.stringify({disabled:button.disabled,selected:next.size,html}));
""")
	assert result["disabled"] is True
	assert result["selected"] == 1
	assert "失败待处理" in result["html"]


def test_material_rows_use_one_selectable_checkbox_per_item_warehouse_group() -> None:
	result = run_js(
		"""
const html=inventory.renderMaterialRows([{
 item_code:'A',item_name:'物料A',warehouse:'W1',total_qty:5,stock_uom:'个：pieza',
 item_group:'物料',locations:[{original_location:'L1',location_qty:2},{original_location:'L2',location_qty:3}]
}]);
console.log(JSON.stringify({html}));
"""
	)
	html = result["html"]
	assert html.count('type="checkbox"') == 1
	assert html.count('rowspan="2"') == 11
	assert "data-selection-key" in html


def test_placeholder_without_a_warehouse_cannot_be_selected() -> None:
	result = run_js(
		"""
const html=inventory.renderCategorizedRows([{
 item_code:'A',item_name:'半成品A',warehouse:'',actual_qty:0,stock_uom:'个：pieza',item_group:'半成品',
 inventory_status:'库位待维护',locations:[{reference_location:'库位待维护',snapshot_location_qty:null,snapshot_date:''}]
}]);
console.log(JSON.stringify({html}));
"""
	)
	assert 'type="checkbox"' in result["html"]
	assert "disabled" in result["html"]


def test_current_page_select_all_ignores_placeholder_rows_and_can_clear_again() -> None:
	result = run_js(
		"""
const groups=[
 {item_code:'A',warehouse:'W1'},
 {item_code:'B',warehouse:'W2'},
 {item_code:'C',warehouse:''}
];
const selected=inventory.updateCurrentPageSelection(groups,new Map(),true);
const cleared=inventory.updateCurrentPageSelection(groups,selected,false);
console.log(JSON.stringify({
 selected:[...selected.values()],
 cleared:cleared.size
}));
"""
	)
	assert result == {
		"selected": [
			{"item_code": "A", "source_warehouse": "W1"},
			{"item_code": "B", "source_warehouse": "W2"},
		],
		"cleared": 0,
	}


def test_shared_page_uses_integer_page_size_and_only_opens_an_unsaved_stock_entry() -> None:
	source = SHARED_JS.read_text(encoding="utf-8")
	assert 'fieldname: "page_length"' in source
	assert 'fieldtype: "Int"' in source
	assert "DEFAULT_PAGE_LENGTH = 200" in source
	assert "MIN_PAGE_LENGTH = 1" in source
	assert "MAX_PAGE_LENGTH = 2500" in source
	assert "get_inventory_movement_context" in source
	assert "prepare_inventory_stock_entry" in source
	assert 'frappe.set_route("Form", "Stock Entry"' in source
	assert "overseas_costing.services.inventory_location_service" not in source
	assert (
		"this.resetSelection();"
		not in source.split("async refresh(", 1)[1].split("renderPager(payload)", 1)[0]
	)
	assert '__("物料移动 ({0})", [this.selected.size])' in source
	assert "this.movementActionDataLabel" not in source
	assert ".menu-item-label" not in source
	assert "aria-disabled" in source
	for forbidden in (".insert(", ".save(", ".submit(", "frappe.client.insert"):
		assert forbidden not in source


@pytest.mark.parametrize("category", ["material", "semi_finished", "finished_goods", "mold"])
def test_inventory_quick_actions_open_native_drafts_only_with_current_permissions_and_company(
	category: str,
) -> None:
	result = run_js(
		f"""
const opened=[], handlers={{}};
const permissions={{Item:true,'Stock Entry':true}};
global.frappe={{model:{{can_create:doctype=>permissions[doctype]}},new_doc:(...args)=>opened.push(args)}};
const button=()=>({{length:1,prop(key,value){{this[key]=value;return this}},attr(key,value){{this[key]=value;return this}},text(){{return this}}}});
const receipt=button(),movement=button(),selected=button();
let html='';
const root={{find(selector){{return selector.includes('receipt')?receipt:selector.includes('movement')?movement:selected}},
 on(event,selector,handler){{handlers[selector]=handler;return this}}}};
global.$=value=>typeof value==='string'?(html=value,root):{{children:()=>({{remove(){{}}}}),append(){{}}}};
const page=Object.assign(Object.create(inventory.InventoryDetailPage.prototype),{{
 config:{{title:'库存明细',category:{json.dumps(category)}}},isMaterial:false,allCompanies:true,
 page:{{body:{{}}}},selected:new Map(),currentGroups:[],fields:{{company:{{get_value:()=>page.company}}}},
 company:'C1',effectiveCompany:'C1',selectionCompany:'C1',canCreateStockEntry:true,canCreateReceipt:true
}});
page.renderShell();page.bindEvents();
const visible={{item:html.includes('data-inventory-action="new-item"'),receipt:html.includes('data-inventory-action="receipt"')}};
handlers['[data-inventory-action="new-item"]']();
handlers['[data-inventory-action="receipt"]']();
page.company='C2';page.updateMovementButton();
const blockedByCompany=receipt.disabled;
handlers['[data-inventory-action="receipt"]']();
page.company='C1';page.canCreateStockEntry=false;page.updateMovementButton();
const receiptStillEnabled=!receipt.disabled;
page.canCreateReceipt=false;page.updateMovementButton();
const blockedByServer=receipt.disabled;
handlers['[data-inventory-action="receipt"]']();
permissions.Item=false;permissions['Stock Entry']=false;
handlers['[data-inventory-action="new-item"]']();
handlers['[data-inventory-action="receipt"]']();
page.renderShell();
const hidden={{item:!html.includes('data-inventory-action="new-item"'),receipt:!html.includes('data-inventory-action="receipt"')}};
console.log(JSON.stringify({{visible,hidden,opened,blockedByCompany,blockedByServer,receiptStillEnabled}}));
"""
	)
	assert result == {
		"visible": {"item": True, "receipt": True},
		"hidden": {"item": True, "receipt": True},
		"opened": [
			["Item"],
			[
				"Stock Entry",
				{"company": "C1", "stock_entry_type": "Material Receipt", "purpose": "Material Receipt"},
			],
		],
		"blockedByCompany": True,
		"blockedByServer": True,
		"receiptStillEnabled": True,
	}


def test_inventory_item_quick_entry_reuses_native_save_and_adds_available_item_fields() -> None:
	result = run_js("""
global.__ = text => text;
const extraNames=[
 'custom_dpci','custom_item_classification','custom_external_code',
 'custom_original_identifier_alias','custom_short_name','custom_sku',
 'custom_specifications','custom_item_short_name','custom_mnemonic_code'
];
const meta={fields:extraNames.map(fieldname=>({fieldname,fieldtype:'Data',label:fieldname}))};
class NativeQuickEntry {
 constructor(doctype){this.doctype=doctype;}
 set_meta_and_mandatory_fields(){this.meta=meta;this.docfields=[{fieldname:'item_code'},{fieldname:'item_group'}];}
 render_dialog(){this.renderedSize=this.size;}
 setup(){this.set_meta_and_mandatory_fields();this.render_dialog();return Promise.resolve(this);}
}
global.frappe={model:{can_create:()=>true},ui:{form:{QuickEntryForm:NativeQuickEntry}}};
(async()=>{
 await inventory.openInventoryItemQuickEntry();
 const entry=frappe.quick_entry;
 const names=entry.docfields.map(field=>field.fieldname);
 const mesLabel=entry.docfields.find(field=>field.fieldname==='custom_item_short_name').label;
 const originalLabel=meta.fields.find(field=>field.fieldname==='custom_item_short_name').label;
 const limited=inventory.inventoryItemQuickFields({fields:[
  {fieldname:'custom_dpci',fieldtype:'Data'},
  {fieldname:'custom_sku',fieldtype:'Data',hidden:1},
  {fieldname:'custom_specifications',fieldtype:'Data',read_only:1}
 ]},[{fieldname:'item_code'}]);
 console.log(JSON.stringify({doctype:entry.doctype,size:entry.renderedSize,names,mesLabel,originalLabel,
  limited:limited.map(field=>field.fieldname)}));
})();
""")
	assert result == {
		"doctype": "Item",
		"size": "large",
		"names": [
			"inventory_item_basic",
			"item_code",
			"custom_specifications",
			"inventory_item_basic_column",
			"item_group",
			"custom_sku",
			"inventory_item_identifiers",
			"custom_dpci",
			"custom_external_code",
			"custom_short_name",
			"custom_mnemonic_code",
			"inventory_item_identifiers_column",
			"custom_item_classification",
			"custom_original_identifier_alias",
			"custom_item_short_name",
		],
		"mesLabel": "MES 物料简称",
		"originalLabel": "custom_item_short_name",
		"limited": ["inventory_item_basic", "item_code", "inventory_item_identifiers", "custom_dpci"],
	}


def test_reset_selection_clears_visible_row_and_header_checkboxes() -> None:
	source = SHARED_JS.read_text(encoding="utf-8")
	reset_selection = source.split("resetSelection() {", 1)[1].split("updateSelectionUi() {", 1)[0]

	assert '"[data-selection-key], [data-select-current-page]"' in reset_selection
	assert '$selectionInputs.prop("checked", false);' in reset_selection
	assert '$selectionInputs.prop("indeterminate", false);' in reset_selection


LIFECYCLE_SETUP = """
const element={length:1,find(){return this},prop(){return this},attr(){return this},
 text(){return this},html(){return this},addClass(){return this},removeClass(){return this}};
function makePage(){
 const values={company:'C1',keyword:'',warehouse:'W1',page_length:1};
 const fields=Object.fromEntries(Object.keys(values).map(k=>[k,{get_value:()=>values[k],
  set_value:async v=>{values[k]=v}}]));
 const page=Object.assign(Object.create(inventory.InventoryDetailPage.prototype),{
  fields,config:{category:'finished_goods'},isMaterial:false,start:0,pageLength:1,requestId:0,
  selected:new Map(),currentGroups:[],company:'C1',effectiveCompany:'C1',
  selectionCompany:'C1',canCreateStockEntry:true,$root:element,$movementButton:element,
  setItemGroupOptions(){},renderPager(){}});
 return {page,values};
}
const group=(code)=>({item_code:code,item_name:'Name '+code,warehouse:'W1',locations:[],bom_usage_status:'used'});
global.frappe={msgprint(){},call:async()=>({message:{bom_usage_scope:'all_companies',company:'C1',groups:[group('A')],can_create_stock_entry:true}})};
"""


def test_product_series_selection_refresh_and_export_keep_the_same_filter() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ NATIVE_AUTOCOMPLETE_SETUP
		+ """
(async()=>{
 const {page}=makePage(),requests=[],names=['NBA Rainbow 亮甲','NWV Waveshell 薇武士'];let downloads=0;
 page.allCompanies=true;page.start=20;
 page.fields.item_group=nativeAutocomplete({fieldname:'item_group',options:[],change:()=>page.refresh(true)});
 page.setItemGroupOptions=inventory.InventoryDetailPage.prototype.setItemGroupOptions;
 page.setItemGroupOptions(names);
 frappe.call=async request=>{requests.push({method:request.method,filters:request.args.filters,start:request.args.start});
  return {message:{company:'C1',inventory_scope:'accessible_companies',bom_usage_scope:'all_companies',
   groups:[],item_group_options:names,can_export_inventory:true,content_base64:''}};};
 frappe.msgprint=message=>{throw Error(message);};
 global.document={body:{appendChild(){}},createElement:()=>({click(){downloads++;},remove(){}})};
 await page.fields.item_group.set_value(names[1]);
 await page.refresh();const selected=page.fields.item_group.get_value();
 await page.exportExcel();await page.fields.item_group.set_value('');
 console.log(JSON.stringify({selected,requests,downloads,options:page.fields.item_group.get_data().map(item=>item.value)}));
})();
"""
	)
	assert result["selected"] == "NWV Waveshell 薇武士"
	assert result["options"] == ["NBA Rainbow 亮甲", "NWV Waveshell 薇武士"]
	assert result["downloads"] == 1
	assert len(result["requests"]) == 4
	for request in result["requests"][:3]:
		assert request["filters"]["item_group"] == "NWV Waveshell 薇武士"
		assert "product_series" not in request["filters"]
	assert result["requests"][0]["start"] == 0
	assert result["requests"][2]["method"].endswith("export_categorized_inventory_detail")
	assert "item_group" not in result["requests"][3]["filters"]


def test_material_page_reads_live_stock_without_snapshot_controls_or_summary() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
 const {page}=makePage();page.config.category='material';page.isMaterial=false;
 let summary='';const originalFind=page.$root.find;
 page.$root.find=function(selector){return selector==='.id-summary'?{text(value){summary=value}}:originalFind.call(this,selector)};
 let request;
 frappe.call=async value=>{request=value;return {message:{company:'C1',bom_usage_scope:'all_companies',
  groups:[],total_count:0,page_count:0,snapshot_options:[{snapshot_key:'SNAPSHOT-1'}]}}};
 await page.refresh();
 console.log(JSON.stringify({method:request.method,category:request.args.category,
  hasSnapshot:Object.hasOwn(request.args.filters,'snapshot_key'),summary}));
})();
"""
	)
	assert result == {
		"method": "deeplinkerp_branding.services.inventory_detail_service.get_inventory_detail_page",
		"category": "material",
		"hasSnapshot": False,
		"summary": "ERP 实时库存 · 0 个物料仓库组 · 当前 0 条",
	}


def test_pending_inventory_auto_refresh_updates_selection_and_disposes_stale_page():
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
 const handlers=new Map(),timers=new Map();let tick=0,calls=0;
 global.setTimeout=fn=>{timers.set(++tick,fn);return tick};global.clearTimeout=id=>timers.delete(id);
 frappe.realtime={on:(event,fn)=>handlers.set(event,fn),off:(event,fn)=>{if(handlers.get(event)===fn)handlers.delete(event)}};
 const {page}=makePage();const row={...group('A'),reversal:{operation_id:'OP',stage:'waiting_inventory'}};
 page.currentGroups=[row];page.selected=inventory.updateCurrentPageSelection([row],page.selected,true);
 frappe.call=async()=>{calls++;throw Error('poll failed')};
 page.syncReversalLifecycle(true);const subscribed=handlers.has('purchase_reversal_progress'),scheduled=timers.size;
 const poll=timers.values().next().value;timers.clear();await poll();
 const failed={stage:page.selected.values().next().value.reversal.stage,blocked:!page.canCreateStockEntry,rows:page.currentGroups.length};
 frappe.call=async()=>{calls++;return {message:{bom_usage_scope:'all_companies',company:'C1',groups:[group('B')],can_create_stock_entry:true,
  selected_reversals:[{item_code:'A',warehouse:'W1',reversal:null}]}}};
 await handlers.get('purchase_reversal_progress')({operation_id:'OP',stage:'completed'});
 const completed={size:page.selected.size,reversal:page.selected.values().next().value.reversal,canMove:page.canCreateStockEntry,timers:timers.size};
 let resolve;frappe.call=()=>new Promise(r=>{resolve=r});const pending=page.refresh();page.syncReversalLifecycle(false);
 resolve({message:{bom_usage_scope:'all_companies',company:'C1',groups:[group('STALE')],can_create_stock_entry:true}});await pending;
 console.log(JSON.stringify({subscribed,scheduled,failed,completed,disposed:{handlers:handlers.size,timers:timers.size,code:page.currentGroups[0].item_code},calls}));
})();
"""
	)
	assert result == {
		"subscribed": True,
		"scheduled": 1,
		"failed": {"stage": "waiting_inventory", "blocked": True, "rows": 1},
		"completed": {"size": 1, "reversal": None, "canMove": True, "timers": 0},
		"disposed": {"handlers": 0, "timers": 0, "code": "B"},
		"calls": 2,
	}


@pytest.mark.parametrize("category", ["material", "semi_finished", "finished_goods", "mold"])
def test_actual_refresh_retains_selection_across_search_filter_paging_and_errors(category: str) -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ f"const category={json.dumps(category)};\n"
		+ """
(async()=>{
 const {page,values}=makePage();
 page.config.category=category;page.isMaterial=false;page.isMaterialCategory=category==='material';page.setSnapshotOptions=()=>{};
 await page.refresh();
 page.selected=inventory.updateCurrentPageSelection(page.currentGroups,page.selected,true);
 values.keyword='B'; frappe.call=async()=>({message:{bom_usage_scope:'all_companies',company:'C1',groups:[group('B')],can_create_stock_entry:true}});
 await page.refresh(true);
 page.selected=inventory.updateCurrentPageSelection(page.currentGroups,page.selected,true);
 values.warehouse=''; page.start=1; await page.refresh();
 const count=page.selected.size;
 page.selected=inventory.updateCurrentPageSelection(page.currentGroups,page.selected,false);
 const offpage=[...page.selected.values()].map(r=>r.item_code);
 frappe.call=async()=>{throw Error('permission denied')}; await page.refresh();
 const failure={count:page.selected.size,permission:page.canCreateStockEntry};
 page.resetSelection();
 console.log(JSON.stringify({count,offpage,failure,reset:page.selected.size}));
})();
"""
	)
	assert result == {"count": 2, "offpage": ["A"], "failure": {"count": 1, "permission": False}, "reset": 0}


def test_company_switch_cancel_keeps_filters_and_selections_and_ignores_pending_response() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
 const {page,values}=makePage();
 page.selected=inventory.updateCurrentPageSelection([group('A')],page.selected,true);
 let resolve; frappe.call=()=>new Promise(r=>resolve=r);
 const loading=page.refresh(); values.company='C2';
 let cancel; frappe.confirm=(message,yes,no)=>{cancel=no};
 const changing=page.changeCompany();
 const pending={company:values.company,warehouse:values.warehouse,loading:page.loading};
 let recoveryCompany,resolveRecovery,recoveryStarted;
 const recovery=new Promise(resolve=>recoveryStarted=resolve);
 frappe.call=({args})=>{recoveryCompany=args.filters.company;recoveryStarted();
  return new Promise(resolve=>resolveRecovery=resolve)};
 cancel(); await recovery;
 const recovering={loading:page.loading,movable:page.canMoveSelection()};
 resolveRecovery({message:{bom_usage_scope:'all_companies',company:'C1',groups:[group('A')],can_create_stock_entry:true}});
 await changing;
 resolve({message:{bom_usage_scope:'all_companies',company:'C2',groups:[group('B')],can_create_stock_entry:true}}); await loading;
 console.log(JSON.stringify({pending,company:values.company,warehouse:values.warehouse,
  count:page.selected.size,effective:page.effectiveCompany,groups:page.currentGroups.length,
  movable:page.canMoveSelection(),loading:page.loading,recoveryCompany,recovering}));
})();
"""
	)
	assert result == {
		"pending": {"company": "C1", "warehouse": "W1", "loading": True},
		"company": "C1",
		"warehouse": "W1",
		"count": 1,
		"effective": "C1",
		"groups": 1,
		"movable": True,
		"loading": False,
		"recoveryCompany": "C1",
		"recovering": {"loading": True, "movable": False},
	}


def test_clearing_company_restores_the_selected_company_without_querying_another() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
 const {page,values}=makePage();
 let calls=0,message;
 frappe.call=async()=>{calls++;return {message:{company:'C2'}}};
 frappe.msgprint=value=>message=value;
 values.company='';
 await page.changeCompany();
 console.log(JSON.stringify({company:values.company,current:page.company,calls,message}));
})();
"""
	)
	assert result == {"company": "C1", "current": "C1", "calls": 0, "message": "请先选择公司或设置默认公司。"}


def test_movement_context_permission_failure_preserves_selection_and_requires_fresh_inventory() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
 const {page}=makePage();page.selected=inventory.updateCurrentPageSelection([group('A')],page.selected,true);
 let calls=0,message;frappe.msgprint=value=>message=value;
 frappe.call=async()=>{calls++;throw Error('permission revoked')};
 await page.openMovementDialog();await page.openMovementDialog();
 const failure={calls,count:page.selected.size,movable:page.canMoveSelection(),message};
 frappe.call=async()=>({message:{bom_usage_scope:'all_companies',company:'C1',groups:[group('A')],can_create_stock_entry:true}});
 await page.refresh();
 console.log(JSON.stringify({failure,recovered:page.canMoveSelection(),count:page.selected.size}));
})();
"""
	)
	assert result == {
		"failure": {"calls": 1, "count": 1, "movable": False, "message": "permission revoked"},
		"recovered": True,
		"count": 1,
	}


@pytest.mark.parametrize("category", ["material", "semi_finished", "finished_goods", "mold"])
def test_persistent_header_reenables_after_initial_and_repeated_refresh(category: str) -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ f"const category={json.dumps(category)};\n"
		+ """
(async()=>{
 const {page}=makePage();page.config.category=category;page.isMaterial=false;page.isMaterialCategory=category==='material';
 page.setSnapshotOptions=()=>{};
 const header={length:1,state:{},prop(key,value){this.state[key]=value;return this}};
 let row={length:1,state:{},prop:header.prop};
 const body={html(value){row={length:1,state:{},prop:header.prop};return this}};
 const events={};
 page.$root={addClass(){return this},removeClass(){return this},
  on(event,selector,callback){events[selector]=callback;return this},
  find(selector){
   if(selector==='tbody') return body;
   if(selector==='[data-select-current-page]') return header;
   if(selector==='[data-selection-key], [data-select-current-page]')
    return {length:2,prop(key,value){header.prop(key,value);row.prop(key,value);return this}};
   return element;
  }};
 page.bindEvents();
 const initialLoad=page.refresh();const during=header.state.disabled;await initialLoad;
 const initial=header.state.disabled;
 events['[data-select-current-page]']({currentTarget:{checked:true}});
 frappe.call=async()=>({message:{bom_usage_scope:'all_companies',company:'C1',groups:[group('B')],can_create_stock_entry:false}});
 await page.refresh();const repeated={disabled:header.state.disabled,checked:header.state.checked};
 events['[data-select-current-page]']({currentTarget:{checked:true}});
 const count=page.selected.size;
 frappe.call=async()=>{throw Error('permission denied')};await page.refresh();const failed=header.state.disabled;
 frappe.call=async()=>({message:{bom_usage_scope:'all_companies',company:'C1',groups:[group('B')],can_create_stock_entry:true}});
 await page.refresh();
 console.log(JSON.stringify({during,initial,repeated,count,failed,recovered:header.state.disabled,
  recoveredChecked:header.state.checked}));
})();
"""
	)
	assert result == {
		"during": True,
		"initial": False,
		"repeated": {"disabled": False, "checked": False},
		"count": 2,
		"failed": True,
		"recovered": False,
		"recoveredChecked": True,
	}


def test_company_confirmation_accept_clears_once_and_cancel_restores_racing_field_edit() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
 const {page,values}=makePage();
 page.selected=inventory.updateCurrentPageSelection([group('A')],page.selected,true);
 let yes,no,calls=0; frappe.confirm=(message,y,n)=>{yes=y;no=n};
 values.company='C2'; const cancelled=page.changeCompany();
 values.company='C3'; no(); await cancelled;
 const cancelCompany=values.company;
 values.company='C2'; const accepted=page.changeCompany();
 frappe.call=async()=>{calls++;return {message:{bom_usage_scope:'all_companies',company:'C2',groups:[group('B')],can_create_stock_entry:true}}};
 yes(); await accepted;
 console.log(JSON.stringify({cancelCompany,company:values.company,warehouse:values.warehouse,
  count:page.selected.size,calls,movable:page.canMoveSelection()}));
})();
"""
	)
	assert result == {
		"cancelCompany": "C1",
		"company": "C2",
		"warehouse": "",
		"count": 0,
		"calls": 1,
		"movable": False,
	}


def test_company_confirmation_dismiss_releases_pending_state_and_reentrant_change_is_ignored() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
 const {page,values}=makePage();let hidden;
 page.selected=inventory.updateCurrentPageSelection([group('A')],page.selected,true);
 page.fields.company.set_value=async value=>{values.company=value;await page.changeCompany()};
 frappe.confirm=()=>({$wrapper:{on(event,callback){hidden=callback}}});
 values.company='C2';const changing=page.changeCompany();
 if (!hidden){console.log(JSON.stringify({handler:false}));return;}
 hidden();await changing;
 console.log(JSON.stringify({handler:true,pending:page.companyChangePending,
  company:values.company,warehouse:values.warehouse,count:page.selected.size}));
})();
"""
	)
	assert result == {"handler": True, "pending": False, "company": "C1", "warehouse": "W1", "count": 1}


def test_loading_unknown_company_and_stale_movement_context_cannot_open_dialog() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
 const {page,values}=makePage();
 page.selected=inventory.updateCurrentPageSelection([group('A')],page.selected,true);
 let calls=0,resolve,dialogs=0;
 frappe.ui={Dialog:function(){dialogs++}};
 frappe.call=()=>{calls++;return new Promise(r=>resolve=r)};
 page.loading=true; await page.openMovementDialog(); page.loading=false;
 page.effectiveCompany=''; await page.openMovementDialog(); page.effectiveCompany='C1';
 const opening=page.openMovementDialog(); ++page.requestId;
 resolve({message:{items:[group('A')]}}); await opening;
 console.log(JSON.stringify({calls,dialogs}));
})();
"""
	)
	assert result == {"calls": 1, "dialogs": 0}


def test_removing_selection_while_movement_context_loads_cannot_open_old_dialog() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
 const {page}=makePage();
 page.selected=inventory.updateCurrentPageSelection([group('A'),group('B')],page.selected,true);
 let resolve,dialogs=0; frappe.ui={Dialog:function(){dialogs++;this.show=()=>{}}};
 frappe.call=()=>new Promise(r=>resolve=r);
 const opening=page.openMovementDialog();page.selected.delete(inventory.selectionKey(group('A')));
 resolve({message:{items:[group('A'),group('B')]}});await opening;
 console.log(JSON.stringify({dialogs,count:page.selected.size}));
})();
"""
	)
	assert result == {"dialogs": 0, "count": 1}


def test_instances_have_independent_selection_and_stale_prepare_cannot_open_stock_entry() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
 const {page}=makePage();const other=makePage().page;
 page.selected=inventory.updateCurrentPageSelection([group('A')],page.selected,true);
 let resolve,opened=0; page.openUnsavedStockEntry=()=>opened++;
 frappe.call=()=>new Promise(r=>resolve=r);
 const preparing=page.prepareMovement({hide(){}},{items:[{item_code:'A',source_warehouse:'W1',qty:1}]},'C1');
 ++page.requestId;resolve({message:{stock_entry:{name:'NEW'}}});await preparing;
 console.log(JSON.stringify({opened,other:other.selected.size,count:page.selected.size}));
})();
"""
	)
	assert result == {"opened": 0, "other": 0, "count": 1}


def test_selected_dialog_removes_individual_offpage_items_and_clears_all() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
const {page}=makePage();
page.selected=inventory.updateCurrentPageSelection([group('A'),group('B')],page.selected,true);
let options,remove,html='';
const wrapper={html(v){html=v},on(event,selector,callback){remove=callback}};
frappe.ui={Dialog:function(o){options=o;this.fields_dict={selections:{$wrapper:wrapper}};this.show=()=>{}}};
global.$=target=>({attr:()=>target.key});
page.openSelectionDialog(); const initial=html;
remove({currentTarget:{key:inventory.selectionKey(group('A'))}});
const remaining=[...page.selected.values()].map(row=>row.item_code);
options.primary_action();
console.log(JSON.stringify({initial,remaining,count:page.selected.size,empty:html}));
"""
	)
	assert "Name A" in result["initial"] and "W1" in result["initial"]
	assert result["remaining"] == ["B"]
	assert result["count"] == 0 and "暂无已选物料" in result["empty"]


def test_all_four_routes_are_thin_wrappers_over_the_shared_component() -> None:
	pages = {
		"inventory_location_detail": "material",
		"semi_finished_inventory_detail": "semi_finished",
		"finished_goods_inventory_detail": "finished_goods",
		"mold_inventory_detail": "mold",
	}
	for folder, category in pages.items():
		page = MODULE_ROOT / "page" / folder
		script = (page / f"{folder}.js").read_text(encoding="utf-8")
		definition = json.loads((page / f"{folder}.json").read_text(encoding="utf-8"))
		assert "InventoryDetail.bootstrap" in script
		assert f'category: "{category}"' in script
		assert "renderMaterialRows" not in script
		assert definition["module"] == "Deeplinkerp Branding"


def test_shared_assets_are_registered_once_in_branding_hooks() -> None:
	hooks = (ROOT / "deeplinkerp_branding/hooks.py").read_text(encoding="utf-8")
	assert "inventory_detail.bundle.js" in hooks
	assert "inventory_detail.bundle.css" in hooks
	assert SHARED_CSS.is_file()


@pytest.mark.parametrize("category", ["material", "semi_finished", "finished_goods", "mold"])
@pytest.mark.parametrize("all_companies", [False, True])
def test_movement_action_is_in_page_content_not_responsive_toolbar(
	category: str, all_companies: bool
) -> None:
	result = run_js(
		f"""
let html='';
const button={{length:1,text(){{return this}},prop(){{return this}},attr(){{return this}}}};
const root={{find(){{return button}}}};
global.$=(value)=>typeof value==='string' ? (html=value,root) :
 {{children:()=>({{remove(){{}}}}),append(){{}}}};
const page=Object.assign(Object.create(inventory.InventoryDetailPage.prototype),{{
 config:{{title:'库存明细',category:{json.dumps(category)}}},isMaterial:false,allCompanies:{json.dumps(all_companies)},
 page:{{body:{{}}}},fields:{{}},selected:new Map(),canCreateStockEntry:false
}});
page.renderShell();
console.log(JSON.stringify({{html}}));
"""
	)
	assert 'data-inventory-action="movement"' in result["html"]
	assert 'class="id-actions"' in result["html"]
	assert ("BOM 用料状态" in result["html"]) == (category == "material")
	assert result["html"].count("</th>") == (9 if category == "material" else 7)
	assert result["html"].count("<col ") == (9 if category == "material" else 7)
	assert "<th>公司</th>" not in result["html"]
	if category != "material":
		headers = result["html"].split("<thead>")[1].split("</thead>")[0]
		assert [
			label
			for _, label in sorted(
				(headers.index(label), label)
				for label in (
					"SKU",
					"产品",
					"型号",
					"颜色",
					"仓库",
					"库位",
					"数量",
				)
			)
		] == ["SKU", "产品", "型号", "颜色", "仓库", "库位", "数量"]
	for label in (
		"参考库位",
		"快照库位数量",
		"库存差异",
		"库存状态",
		"快照日期",
		"DPCI",
		"外部编码",
		"原始标识/别名",
	):
		assert label not in result["html"]
	source = SHARED_JS.read_text(encoding="utf-8")
	assert 'add_inner_button("物料移动' not in source
	assert "'[data-inventory-action=\"movement\"]'" in source


def test_bom_status_renders_on_material_and_categorized_pages() -> None:
	result = run_js("""
const group={item_code:'A',item_name:'成品A',warehouse:'W1',display_warehouse:'父仓库',warehouse_location:'P04R01S',actual_qty:1,stock_uom:'个：pieza',
 dpci:'AUX-DPCI',external_code:'AUX-EXTERNAL',original_identifier_alias:'AUX-ALIAS',
 inventory_status:'库存一致',difference_qty:87654,bom_usage_status:'used',total_qty:1,
 locations:[{reference_location:'库位待维护',original_location:'L1',location_qty:1,
 snapshot_location_qty:98765,snapshot_date:'2026-09-29'}]};
const categorized=inventory.renderCategorizedRows([group]);
const material=inventory.renderMaterialRows([group]);
const unused=inventory.renderMaterialRows([{...group,bom_usage_status:'unused'}]);
const missing=inventory.renderMaterialRows([{...group,bom_usage_status:undefined}]);
console.log(JSON.stringify({categorized,material,unused,missing,categorizedEmpty:inventory.renderCategorizedRows([]),
 materialEmpty:inventory.renderMaterialRows([])}));
""")
	assert "已用于 BOM" in result["categorized"] and "已用于 BOM" in result["material"]
	assert "库位待维护" not in result["categorized"]
	assert "父仓库" in result["categorized"] and "P04R01S" in result["categorized"]
	assert ">W1</td>" not in result["categorized"]
	assert result["categorized"].count("<td") == 9
	for removed_value in (
		"库存一致",
		"87654",
		"98765",
		"2026-09-29",
		"AUX-DPCI",
		"AUX-EXTERNAL",
		"AUX-ALIAS",
	):
		assert removed_value not in result["categorized"]
	assert result["material"].count("<td") == 13
	assert "未用于 BOM" in result["unused"] and "is-difference" in result["unused"]
	assert "未用于 BOM" not in result["missing"] and ">—</td>" in result["missing"]
	assert 'colspan="9"' in result["categorizedEmpty"]
	assert 'colspan="13"' in result["materialEmpty"]


def test_multiple_snapshot_locations_render_one_live_inventory_row() -> None:
	result = run_js("""
const html=inventory.renderCategorizedRows([{
 item_code:'I1',warehouse:'W1',actual_qty:12,stock_uom:'kg',bom_usage_status:'used',
 locations:[{reference_location:'A-01',snapshot_location_qty:5,snapshot_date:'2026-09-29'},
 {reference_location:'A-02',snapshot_location_qty:7,snapshot_date:'2026-09-29'}]
}]);
console.log(JSON.stringify({html}));
""")
	html = result["html"]
	assert html.count("<tr>") == 1
	assert html.count("<td") == 9
	assert "rowspan=" not in html
	assert html.count('class="id-quantity"') == 1
	assert html.count('type="checkbox"') == 1
	assert "A-01" not in html and "A-02" not in html
	assert "2026-09-29" not in html


def test_inventory_renders_escaped_product_group_with_actual_group_fallback() -> None:
	result = run_js("""
const group={item_code:'I1',warehouse:'W1',actual_qty:2,bom_usage_status:'used',
 item_group:'PROCESS-LEAF',display_item_group:'NFA <Product>'};
console.log(JSON.stringify({product:inventory.renderCategorizedRows([group]),
 fallback:inventory.renderCategorizedRows([{...group,display_item_group:undefined}])}));
""")
	assert "NFA &lt;Product&gt;" in result["product"]
	assert "PROCESS-LEAF" not in result["product"]
	assert "PROCESS-LEAF" in result["fallback"]


@pytest.mark.parametrize("category", ["material", "semi_finished", "finished_goods", "mold"])
def test_color_is_displayed_only_for_semi_finished_and_finished_goods(category: str) -> None:
	result = run_js(f"""
const category={json.dumps(category)};
const group={{item_code:'I1',warehouse:'W1',item_name:'Item',color:'Negro <Black>',
 display_item_group:'PRODUCT-GROUP',actual_qty:3,stock_uom:'kg',bom_usage_status:'used'}};
console.log(JSON.stringify({{html:inventory.renderCategorizedRows([group],new Set(),category),
 empty:inventory.renderCategorizedRows([],new Set(),category),
 blank:inventory.renderCategorizedRows([{{...group,color:null}}],new Set(),category)}}));
""")
	show_color = category in ("semi_finished", "finished_goods")
	assert ("Negro &lt;Black&gt;" in result["html"]) is show_color
	assert "Negro <Black>" not in result["html"]
	assert result["html"].count("<td") == (10 if show_color else 9)
	assert f'colspan="{10 if show_color else 9}"' in result["empty"]
	if show_color:
		assert ">—</td>" in result["blank"]
		assert (
			result["html"].index("Negro &lt;Black&gt;")
			< result["html"].index(">PRODUCT-GROUP</td>")
			< result["html"].index(">W1 ")
		)


@pytest.mark.parametrize("category", ["material", "semi_finished", "finished_goods", "mold"])
def test_cross_company_rows_are_visible_but_only_operating_company_rows_can_be_selected(category) -> None:
	result = run_js(
		"const category="
		+ json.dumps(category)
		+ ";\n"
		+ """
const groups=[{item_code:'I1',warehouse:'WA',company:'C1',actual_qty:2,bom_usage_status:'used'},
 {item_code:'I1',warehouse:'WB',company:'C2',actual_qty:3,bom_usage_status:'used'},
 {item_code:'I2',warehouse:'',company:'',actual_qty:0,bom_usage_status:'unused'}];
const selectedC1=inventory.updateCurrentPageSelection(groups,new Map(),true,'C1');
const selectedC2=inventory.updateCurrentPageSelection(groups,new Map(),true,'C2');
const html=inventory.renderCategorizedRows(groups,new Set(),category,{allCompanies:true,operationCompany:'C1'});
console.log(JSON.stringify({html,c1:[...selectedC1.values()].map(row=>row.source_warehouse),
 c2:[...selectedC2.values()].map(row=>row.source_warehouse),
 empty:inventory.renderCategorizedRows([],new Set(),category,{allCompanies:true,operationCompany:'C1'})}));
"""
	)
	assert result["c1"] == ["WA"] and result["c2"] == ["WB"]
	assert result["html"].count("<tr>") == 3
	assert result["html"].count(" disabled") == 2
	assert ">C1</td>" not in result["html"] and ">C2</td>" not in result["html"]
	column_count = 10 if category in ("semi_finished", "finished_goods") else 9
	assert result["html"].count("<td") == 3 * column_count
	assert "请切换操作公司" in result["html"]
	assert f'colspan="{column_count}"' in result["empty"]


def test_cross_company_filters_keep_operating_company_but_do_not_restrict_warehouse_search() -> None:
	result = run_js("""
const fields={};
const page={add_field(df){fields[df.fieldname]={df,value:df.default??'',get_value(){return this.value}};
 return fields[df.fieldname]},set_primary_action(){},add_inner_button(){}};
const view={page,config:{category:'material'},allCompanies:true,isMaterial:false,refresh(){}};
inventory.InventoryDetailPage.prototype.makeFilters.call(view);
fields.company.value='C1';
console.log(JSON.stringify({label:fields.company.df.label,warehouseQuery:fields.warehouse.df.get_query(),
 filters:inventory.InventoryDetailPage.prototype.filters.call(view)}));
""")
	assert result == {
		"label": "操作公司",
		"warehouseQuery": {"filters": {}},
		"filters": {"company": "C1", "only_with_stock": 0, "all_companies": 1},
	}


def test_cross_company_page_keeps_the_same_rows_when_operating_company_changes() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
const requests=[],outcomes=[];
frappe.call=async request=>{requests.push(request.args.filters);return {message:{company:request.args.filters.company,
 inventory_scope:'accessible_companies',bom_usage_scope:'all_companies',can_create_stock_entry:true,
 groups:[{...group('A'),warehouse:'WA',company:'C1'},{...group('B'),warehouse:'WB',company:'C2'}]}}};
for(const company of ['C1','C2']){
 const {page,values}=makePage();page.allCompanies=true;page.company=company;values.company=company;
 await page.refresh();outcomes.push({companies:page.currentGroups.map(row=>row.company),canMove:page.canCreateStockEntry});
}
console.log(JSON.stringify({requests,outcomes}));
})();
"""
	)
	assert [request["all_companies"] for request in result["requests"]] == [1, 1]
	assert [request["company"] for request in result["requests"]] == ["C1", "C2"]
	assert result["outcomes"] == [{"companies": ["C1", "C2"], "canMove": True}] * 2


@pytest.mark.parametrize("category", ["material", "semi_finished", "finished_goods", "mold"])
@pytest.mark.parametrize("all_companies", [False, True])
def test_switching_operating_company_preserves_cross_company_filters_and_clears_selection(
	category, all_companies
):
	result = run_js(
		LIFECYCLE_SETUP
		+ f"""
(async()=>{{
 const {{page,values}}=makePage();page.config.category={json.dumps(category)};
 page.allCompanies={json.dumps(all_companies)};
 values.item_group='PRODUCT-A';values.keyword='ITEM';values.only_with_stock=1;
 page.fields.item_group={{get_value:()=>values.item_group,set_value:async value=>{{values.item_group=value}}}};
 page.fields.only_with_stock={{get_value:()=>values.only_with_stock}};
 page.selected=inventory.updateCurrentPageSelection([group('A')],new Map(),true);
 frappe.confirm=(_message,yes)=>yes();
 let request;
 page.refresh=async function(reset){{request={{reset,filters:this.filters()}}}};
 values.company='C2';await page.changeCompany();
 console.log(JSON.stringify({{request,company:page.company,selected:page.selected.size,effective:page.effectiveCompany}}));
}})();
"""
	)
	filters = {
		"company": "C2",
		"keyword": "ITEM",
		"warehouse": "W1" if all_companies else "",
		"item_group": "PRODUCT-A" if all_companies else "",
		"only_with_stock": 1,
	}
	# Empty values are omitted from the request.
	filters = {key: value for key, value in filters.items() if value != ""}
	if all_companies:
		filters["all_companies"] = 1
	assert result == {
		"request": {"reset": True, "filters": filters},
		"company": "C2",
		"selected": 0,
		"effective": "",
	}


@pytest.mark.parametrize("scope,owner", [("company", "C1"), ("accessible_companies", "")])
def test_cross_company_page_rejects_missing_scope_or_missing_warehouse_owner(scope, owner) -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ f"""
(async()=>{{
 const {{page}}=makePage();page.allCompanies=true;let summary='';
 const originalFind=page.$root.find;
 page.$root.find=function(selector){{return selector==='.id-summary'?{{text(value){{summary=value}}}}:originalFind.call(this,selector)}};
 frappe.call=async()=>({{message:{{company:'C1',inventory_scope:{json.dumps(scope)},bom_usage_scope:'all_companies',
 groups:[{{...group('A'),company:{json.dumps(owner)}}}]}}}});
 await page.refresh();console.log(JSON.stringify({{summary,groups:page.currentGroups.length,canMove:page.canCreateStockEntry}}));
}})();
"""
	)
	assert result == {"summary": "跨公司库存范围读取失败，请刷新页面后重试。", "groups": 0, "canMove": False}


def test_cross_company_select_all_state_counts_only_the_operating_company() -> None:
	result = run_js("""
const groups=[{item_code:'I1',warehouse:'WA',company:'C1'},{item_code:'I1',warehouse:'WB',company:'C2'}];
const state={};const header={length:1,prop(key,value){state[key]=value;return this}};
const page={allCompanies:true,currentGroups:groups,selected:inventory.updateCurrentPageSelection(groups,new Map(),true,'C1'),
 company:'C1',effectiveCompany:'C1',selectionCompany:'C1',fields:{company:{get_value:()=> 'C1'}},
 $root:{find:()=>header},updateMovementButton(){}};
inventory.InventoryDetailPage.prototype.updateSelectionUi.call(page);
console.log(JSON.stringify(state));
""")
	assert result == {"disabled": False, "checked": True, "indeterminate": False}


def test_inventory_page_rejects_missing_or_older_bom_usage_contract() -> None:
	result = run_js(
		LIFECYCLE_SETUP
		+ """
(async()=>{
 const {page}=makePage();let summary='';
 page.$root={...element,find(selector){
  if(selector==='.id-summary') return {text(value){summary=value;return this}};
  return element;
 }};
 const outcomes=[];
 for(const message of [
  {company:'C1',groups:[group('A')],can_create_stock_entry:true},
  {bom_usage_scope:'all_companies',company:'C1',groups:[{...group('A'),bom_usage_status:undefined}],can_create_stock_entry:true},
 ]){
  frappe.call=async()=>({message});await page.refresh();
  outcomes.push({summary,groups:page.currentGroups.length,canMove:page.canCreateStockEntry});
 }
 let exportWarning='';frappe.msgprint=value=>exportWarning=value;
 page.canExportInventory=true;
 frappe.call=async()=>({message:{file_name:'old.xlsx',content_base64:'AA=='}});
 await page.exportExcel();
 console.log(JSON.stringify({outcomes,exportWarning}));
})();
"""
	)
	assert result["outcomes"] == [
		{"summary": "BOM 用料状态读取失败，请刷新页面后重试。", "groups": 0, "canMove": False},
		{"summary": "BOM 用料状态读取失败，请刷新页面后重试。", "groups": 0, "canMove": False},
	]
	assert result["exportWarning"] == "BOM 用料状态读取失败，请刷新页面后重试。"


@pytest.mark.parametrize("category", ["material", "semi_finished", "finished_goods", "mold"])
def test_all_inventory_pages_send_bom_filter_as_stable_code(category: str) -> None:
	result = run_js(f"""
const fields={{}};
const page={{
 add_field(df){{
  const field={{df,value:df.default ?? '',get_value(){{return this.value}},set_value(value){{this.value=value}}}};
  fields[df.fieldname]=field;return field;
 }},set_primary_action(){{}},add_inner_button(){{}}
}};
const view={{page,config:{{category:{json.dumps(category)}}},isMaterial:false,
 isMaterialCategory:{json.dumps(category == "material")},refresh(){{}}}};
inventory.InventoryDetailPage.prototype.makeFilters.call(view);
fields.bom_usage_status.set_value('used');
console.log(JSON.stringify({{options:fields.bom_usage_status.df.options,filters:
 inventory.InventoryDetailPage.prototype.filters.call(view),defaultStock:fields.only_with_stock.get_value(),
 hasSnapshot:Boolean(fields.snapshot_key),hasReference:Boolean(fields.reference_location)}}));
""")
	assert result["options"][0] == {"value": "", "label": "全部"}
	assert [option["value"] for option in result["options"][1:]] == ["used", "unused"]
	assert result["filters"] == {"bom_usage_status": "used", "only_with_stock": 0}
	assert result["defaultStock"] == 0
	assert result["hasSnapshot"] is False
	assert result["hasReference"] is False


@pytest.mark.parametrize("count,can_create", [(0, True), (1, True), (200, True), (2, False)])
def test_content_movement_action_preserves_count_and_creation_permission(
	count: int, can_create: bool
) -> None:
	result = run_js(
		f"""
const state={{}};
const button={{length:1,text(v){{state.label=v;return this}},
 prop(k,v){{state[k]=v;return this}},attr(k,v){{state[k]=v;return this}}}};
inventory.InventoryDetailPage.prototype.updateMovementButton.call({{
 $movementButton:button,selected:new Map(Array.from({{length:{count}}},(_,i)=>[i,{{}}])),
 canCreateStockEntry:{json.dumps(can_create)},movementDisabledReason:'权限说明'
}});
console.log(JSON.stringify(state));
"""
	)
	assert result == {
		"label": f"物料移动 ({count})",
		"disabled": not can_create or count == 0,
		"aria-disabled": "true" if not can_create or count == 0 else "false",
		"title": "权限说明",
	}


def test_flat_table_keeps_empty_locations_editable_without_expanded_rows():
	result = run_js("""
const groups=[{item_code:"A",item_name:"IP 16",color:"Morado",display_item_group:"Rainbow 2.0",
  stock_uom:"pieza",actual_qty:9,warehouse:"W1",warehouse_location:"P01R34P",can_edit_location:true},
  {item_code:"B",item_name:"IP 16",color:"Azul",display_item_group:"Rainbow 2.0",
  stock_uom:"pieza",actual_qty:0,warehouse:"",warehouse_location:"",can_edit_location:true}];
const html=inventory.renderFlatStockRows(groups,new Set(),"semi_finished",{showSelection:true});
console.log(JSON.stringify({html}));
""")
	assert result["html"].count("<tr>") == 2 and result["html"].count("<td") == 14
	assert ">Morado</td>" in result["html"] and ">Azul</td>" in result["html"]
	assert "aria-expanded=" not in result["html"]
	assert 'title="编辑库位">—</button>' in result["html"]
	assert '<td class="id-quantity">0</td>' in result["html"]
	assert "disabled" in result["html"] and "data-selection-key" in result["html"]
