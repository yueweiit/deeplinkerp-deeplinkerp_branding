(function (root, factory) {
    if (typeof module === "object" && module.exports) module.exports = factory;
    root.DeepLinkERPCNCashJournalReview = factory(root);
})(typeof globalThis !== "undefined" ? globalThis : this, function (root) {
    "use strict";

    const api = "deeplinkerp_branding.services.cn_cash_book_review";
    const labels = {
        review:"Rules Uncertain", rule:"Matched by Rules", linked:"Already Linked", bank:"Bank Transactions",
        conflict:"Possible duplicate or conflicting bank reference", no_candidate:"No matching approval found.",
        uncertain:"Insufficient matching evidence", income:"Bank receipt", no_access:"Approval data is unavailable",
        ai:"AI preselected", manual:"Manually selected", blank:"Left blank", contested:"Payment also suggested for another transaction",
    };
    const t = (label, values, context) => root.__(label, values, context);
    const esc = value => root.frappe.utils.escape_html(String(value ?? ""));

    class ReviewDialog {
        constructor({scope, period, importing, onConfirm, approvalLink}) {
            Object.assign(this, {scope, period, importing, onConfirm, approvalLink});
            this.manual = {};
            this.suggestions = {};
            this.view = "review";
            this.dialog = new root.frappe.ui.Dialog({
                title:t(importing ? "Import Bank Statement" : "Approval Match Preview"),
                size:"extra-large",
                fields:[{fieldname:"preview", fieldtype:"HTML"}],
                onhide:() => { this.closed = true; root.clearTimeout(this.timer); },
            });
            this.dialog.$wrapper.one("hidden.bs.modal", () => this.dialog.$wrapper.remove());
            this.dialog.set_secondary_action(() => this.dialog.hide());
            this.dialog.set_secondary_action_label(t("Close"));
            this.body = this.dialog.fields_dict.preview.$wrapper.addClass("cash-journal-review");
            this.body.on("change", "input[data-choice]", event => this.choose(event.currentTarget));
            this.body.on("click", "[data-clear]", event => this.clear(event.currentTarget));
            this.body.on("click", "[data-tab]", event => this.switchTab(event.currentTarget));
            this.body.on("keydown", "[data-tab]", event => this.navigateTabs(event));
        }
        show() {
            this.dialog.show();
            if (this.importing) {
                this.body.html(`<div class="journal-upload">
                    <label>${esc(t("Bank Statement (.xlsx)"))}
                        <input type="file" class="form-control" accept=".xlsx">
                    </label><p class="text-muted">
                        ${esc(t("Include the transaction date, bank reference and income or expense amount."))}
                    </p><div class="journal-upload-error" role="alert"></div></div>`);
                this.body.find("input").on("change", () => this.load());
            } else {
                this.load();
            }
        }
        async load() {
            if (this.loading || this.closed) return;
            const input = this.body.find("input[type=file]");
            const file = input[0]?.files?.[0];
            if (this.importing && !file) return;
            this.loading = true;
            if (this.importing) {
                input.prop("disabled", true);
                this.note("Reading bank statement…");
            } else {
                this.body.html(`<p class="text-muted" role="status">${esc(t("Preparing approval matches…"))}</p>`);
            }
            try {
                const result = this.importing ? await this.upload(file) : await this.call("preview_journal", {
                    ...this.scope, ...this.period,
                });
                if (this.closed) return;
                this.batch = result;
                this.aiState = result.ai_state;
                this.pollUntil = Date.now() + 180000;
                this.dialog.set_title(t("Approval Match Preview"));
                this.dialog.set_primary_action(t("Confirm"), () => this.confirm());
                this.render();
                if (this.aiState === "pending") this.schedulePoll();
            } catch (error) {
                if (this.closed) return;
                if (this.importing) this.note(error.message || "Could not preview the bank statement.", true);
                else this.body.text(t("Could not prepare approval matches. Close the preview and try again."));
            } finally {
                this.loading = false;
                input.prop("disabled", false).val("");
            }
        }
        async upload(file) {
            const body = new root.FormData();
            for (const [key, value] of Object.entries(this.scope)) body.append(key, value);
            body.append("file", file);
            const response = await root.fetch(`/api/method/${api}.preview_import`, {
                method:"POST", credentials:"same-origin", body,
                headers:{"X-Frappe-CSRF-Token":root.frappe.csrf_token},
            });
            const result = await response.json();
            if (!response.ok || !result.message?.rows) {
                const message = result._server_messages && JSON.parse(result._server_messages)[0];
                throw new Error(message ? JSON.parse(message).message : t("Could not preview the bank statement."));
            }
            return result.message;
        }
        async call(method, args) {
            const result = await root.frappe.call({method:`${api}.${method}`, type:"POST", args});
            return result.message;
        }
        schedulePoll() {
            this.timer = root.setTimeout(() => this.poll(), 1600);
        }
        async poll() {
            if (this.closed) return;
            try {
                const result = await this.call("review_status", {review:this.batch.review});
                if (this.closed) return;
                this.aiState = result.state;
                this.suggestions = result.suggestions;
            } catch {
                // A transient request failure should not erase the available choices.
            }
            if (Date.now() >= this.pollUntil && this.aiState === "pending") this.aiState = "unavailable";
            if (this.aiState === "pending") this.schedulePoll();
            else this.render();
        }
        note(message, error = false) {
            this.body.find(".journal-upload-error").toggleClass("text-danger", error).text(t(message));
        }
        selected(row) {
            if (Object.hasOwn(this.manual, row.id)) return this.manual[row.id];
            return row.selected || this.suggestions[row.id]?.choice || null;
        }
        choose(radio) {
            this.manual[radio.dataset.row] = radio.value;
            this.render(radio.id);
        }
        clear(button) {
            this.manual[button.dataset.clear] = null;
            this.render(`cash-review-${button.dataset.clear}-0`);
        }
        switchTab(button) {
            this.view = button.dataset.tab;
            this.render(button.id);
        }
        navigateTabs(event) {
            const tabs = this.body.find("[data-tab]").toArray();
            const next = {ArrowLeft:-1, ArrowRight:1}[event.key];
            if (!next) return;
            event.preventDefault();
            tabs[(tabs.indexOf(event.currentTarget) + next + tabs.length) % tabs.length].click();
        }
        render(focusId = this.body.find(":focus").attr("id")) {
            const {rows, filename, scope} = this.batch;
            const groupNames = ["review", "rule", "linked", "bank"];
            const groups = Object.fromEntries(groupNames.map(key => [key, rows.filter(row => row.group === key)]));
            const withTabs = Boolean(groups.review.length);
            const activeRows = withTabs ? groups[this.view] : rows;
            const tabs = withTabs ? `<div class="journal-review-tabs" role="tablist" aria-label="${esc(t("Match Results"))}">
                ${groupNames.filter(key => groups[key]?.length).map(key => `<button type="button" role="tab"
                    id="journal-tab-${key}" data-tab="${key}" aria-controls="journal-review-panel"
                    aria-selected="${key === this.view}" tabindex="${key === this.view ? 0 : -1}">
                    ${esc(t(labels[key]))} ${groups[key].length}</button>`).join("")}</div>` : "";
            const waiting = this.aiState === "pending";
            const warning = {pending:"AI is reviewing uncertain matches…", unavailable:"AI suggestions are unavailable. You can still choose approvals.",
                partial:"AI could not review every transaction. You can choose the remaining approvals."}[this.aiState];
            const newCount = rows.filter(row => row.action === "new").length;
            const linkedCount = rows.filter(row => this.selected(row)).length;
            const blocked = rows.filter(row => row.action === "conflict").length;
            const blank = rows.filter(row => row.group === "review" && row.bank.direction === "expense" &&
                row.action !== "conflict" && !this.selected(row)).length;
            const totals = [
                [newCount, "New bank rows: {0}"], [linkedCount, "Approvals to link: {0}"],
                [blank, "Approvals left blank: {0}"], [blocked, "Bank rows skipped: {0}"],
            ].filter(([count]) => count).map(([count, label]) => t(label, [count]));
            const heading = [filename, scope.company, scope.account, scope.currency].filter(Boolean).join(" · ");
            this.body.html(`<p class="text-muted journal-review-scope">${esc(heading)}</p>${tabs}
                ${warning ? `<p class="journal-review-state text-muted" role="status">${esc(t(warning))}</p>` : ""}
                <div id="journal-review-panel"${withTabs ? ` role="tabpanel" aria-labelledby="journal-tab-${this.view}"` : ""}>
                    ${this.table(activeRows, withTabs && this.view === "review")}
                </div><p class="text-muted journal-review-totals" aria-live="polite">${esc(totals.join(" · "))}</p>`);
            const primary = this.importing && newCount ? "Confirm Bank Import" : "Confirm Batch Match";
            this.dialog.get_primary_btn().text(t(primary)).prop("disabled", waiting || this.saving || !newCount && !linkedCount);
            if (focusId) root.document.getElementById(focusId)?.focus({preventScroll:true});
        }
        table(rows, editable) {
            if (!rows.length) return `<p class="text-muted">${esc(t("No bank transactions in the selected period."))}</p>`;
            const showImportStatus = this.importing;
            const columns = ["Transaction Date", "Bank Reference or Receipt Number", "Counterparty", "Transaction Summary",
                "Receipt or Payment", "Amount", "DingTalk Approval Number"];
            if (editable || showImportStatus) columns.push("Match Results");
            const cells = rows.map(row => this.bankRow(row, editable, showImportStatus));
            return `<div class="journal-review-grid"><table class="table">
                <thead><tr>${columns.map(label => `<th scope="col">${esc(t(label))}</th>`).join("")}</tr></thead>
                <tbody>${cells.join("")}</tbody></table></div>`;
        }
        bankRow(row, editable, showImportStatus) {
            const {bank} = row;
            const pick = this.selected(row);
            const chosen = row.candidates.find(candidate => candidate.choice === pick);
            const approval = row.approval || chosen;
            const canChoose = editable && row.candidates.length;
            const source = canChoose ? row.candidates.map((candidate, index) => this.option(row, candidate, index, pick)).join("") :
                this.link(approval);
            const status = editable || showImportStatus ? `<td class="journal-review-result">${this.status(row, pick, chosen, editable)}</td>` : "";
            return `<tr data-bank="${esc(row.id)}"><td class="journal-review-date">${esc(root.frappe.datetime.str_to_user(bank.posting_date))}</td>
                <td>${esc(bank.reference_number)}</td><td>${esc(bank.counterparty)}</td><td>${esc(bank.summary)}</td>
                <td>${esc(t(bank.direction, null, "CN Cash Journal Entry"))}</td>
                <td class="journal-review-money">${esc(root.DeepLinkERPMexicoExpenseMoney.format(bank.amount, this.scope.currency))}</td>
                <td class="journal-review-approval">${source}</td>${status}</tr>`;
        }
        link(approval) {
            if (!approval) return "";
            return approval.url ? this.approvalLink(approval) : esc(approval.number);
        }
        option(row, candidate, index, pick) {
            const id = `cash-review-${row.id}-${index}`;
            return `<div class="journal-review-option">
                <input type="radio" id="${esc(id)}" name="approval-${esc(row.id)}" data-choice data-row="${esc(row.id)}"
                    value="${esc(candidate.choice)}"${candidate.choice === pick ? " checked" : ""}
                    aria-label="${esc(t("Select approval {0}", [candidate.number]))}">
                <div>${this.link(candidate)}<label for="${esc(id)}" class="text-muted">
                    ${esc([candidate.date, candidate.payee, candidate.summary].filter(Boolean).join(" · "))}</label></div>
                </div>`;
        }
        status(row, pick, chosen, editable) {
            const suggestion = this.suggestions[row.id];
            const isManual = Object.hasOwn(this.manual, row.id);
            const mark = isManual ? (pick ? "manual" : "blank") : suggestion?.status || row.status;
            const fallback = row.status === "rule" ? "Matched by Rules" : labels[row.status];
            const state = labels[mark] || fallback;
            const clue = suggestion?.clue && !isManual ? `<div class="text-muted">${esc(t("Shared evidence: {0}", [suggestion.clue]))}</div>` : "";
            const clear = editable && chosen ? `<button class="btn btn-default btn-xs" type="button"
                data-clear="${esc(row.id)}">${esc(t("Clear Selection"))}</button>` : "";
            const action = this.importing && row.action !== "conflict" ?
                `<div class="text-muted">${esc(t(row.action === "new" ? "New bank row" : "Already in journal"))}</div>` : "";
            return `<span>${esc(t(state))}</span>${action}${clue}${clear}`;
        }
        async confirm() {
            if (this.closed || this.saving || this.aiState === "pending") return;
            const selected = this.batch.rows.flatMap(row => {
                const choice = this.selected(row);
                return choice ? [[row.id, choice]] : [];
            });
            this.saving = true;
            this.dialog.get_primary_btn().prop("disabled", true);
            try {
                const result = await this.call("confirm_review", {
                    review:this.batch.review, selections:JSON.stringify(Object.fromEntries(selected)),
                });
                this.dialog.hide();
                root.frappe.show_alert({indicator:"green", message:t("Bank rows imported: {0}. Approvals linked: {1}.",
                    [result.imported, result.linked])});
                await this.onConfirm();
            } catch {
                // The server explains stale evidence or conflicts. Keep the user's choices in view.
            } finally {
                this.saving = false;
                if (!this.closed) this.render();
            }
        }
    }
    return {ReviewDialog};
});
