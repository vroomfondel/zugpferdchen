"use strict";

document.addEventListener("submit", (event) => {
  const text = event.target.dataset.confirm;
  if (text && !window.confirm(text)) event.preventDefault();
});

const SCALE = 10000n;

// Fixed point with four decimals, mirrors parse_decimal() on the server
function parseFixed(text) {
  let value = text.replace(/[\s€]/g, "");
  if (value.includes(",")) value = value.replace(/\./g, "").replace(",", ".");
  else if (/^-?[1-9]\d{0,2}(\.\d{3})+$/.test(value)) return null;
  const match = /^(-?)(\d*)(?:\.(\d{0,4})0*)?$/.exec(value);
  if (!match || !(match[2] || match[3])) return null;
  const number = BigInt(match[2] || "0") * SCALE + BigInt((match[3] || "").padEnd(4, "0"));
  return match[1] ? -number : number;
}

function roundHalfUp(numerator, denominator) {
  const absolute = numerator < 0n ? -numerator : numerator;
  const rounded = (absolute * 2n + denominator) / (denominator * 2n);
  return numerator < 0n ? -rounded : rounded;
}

function formatCents(cents) {
  const absolute = cents < 0n ? -cents : cents;
  const euros = (absolute / 100n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${cents < 0n ? "-" : ""}${euros},${(absolute % 100n).toString().padStart(2, "0")} €`;
}

function setupLines() {
  const body = document.getElementById("lines");
  if (!body) return;
  const totals = document.getElementById("totals");
  const field = (row, name) => row.querySelector(`[name=line_${name}]`);

  function entry(label, value) {
    const term = document.createElement("dt");
    term.textContent = label;
    const data = document.createElement("dd");
    data.textContent = value;
    totals.append(term, data);
  }

  function recalculate() {
    const basis = new Map();
    for (const row of body.rows) {
      const quantity = parseFixed(field(row, "quantity").value);
      const price = parseFixed(field(row, "unit_price").value);
      const cell = row.querySelector("[data-net]");
      if (quantity === null || price === null) {
        cell.textContent = "–";
        continue;
      }
      const net = roundHalfUp(quantity * price, 1000000n);
      const rate = Number(field(row, "vat_rate").value);
      cell.textContent = formatCents(net);
      basis.set(rate, (basis.get(rate) || 0n) + net);
    }
    totals.replaceChildren();
    let netSum = 0n;
    let taxSum = 0n;
    const taxes = [...basis].sort((a, b) => b[0] - a[0]).map(([rate, amount]) => {
      const tax = roundHalfUp(amount * BigInt(rate), 100n);
      netSum += amount;
      taxSum += tax;
      return [rate, amount, tax];
    });
    entry("Netto", formatCents(netSum));
    for (const [rate, amount, tax] of taxes) entry(`USt ${rate} % auf ${formatCents(amount)}`, formatCents(tax));
    entry("Brutto", formatCents(netSum + taxSum));
  }

  document.getElementById("add-line").addEventListener("click", () => {
    const last = body.rows[body.rows.length - 1];
    const row = last.cloneNode(true);
    field(row, "description").value = "";
    field(row, "unit_price").value = "";
    field(row, "quantity").value = "1";
    field(row, "unit").value = field(last, "unit").value;
    field(row, "vat_rate").value = field(last, "vat_rate").value;
    const highest = Math.max(0, ...[...body.rows].map((r) => Number(field(r, "position").value) || 0));
    field(row, "position").value = highest + 1;
    body.append(row);
    field(row, "description").focus();
    recalculate();
  });
  body.addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove]");
    if (!button) return;
    const row = button.closest("tr");
    if (body.rows.length > 1) row.remove();
    else for (const name of ["description", "unit_price"]) field(row, name).value = "";
    recalculate();
  });
  body.addEventListener("input", recalculate);

  // Mirrors parse_exemption(): no VAT at all within a VAT group
  const exemption = document.getElementById("exemption");
  const vatGroup = document.querySelector("[data-vat-group]");
  exemption.addEventListener("change", () => {
    if (!exemption.dataset.outsideVat.split(" ").includes(exemption.value)) return;
    for (const row of body.rows) field(row, "vat_rate").value = "0";
    recalculate();
  });
  vatGroup.addEventListener("change", () => {
    if (!vatGroup.checked && exemption.value !== "vat_group") return;
    exemption.value = vatGroup.checked ? "vat_group" : "";
    exemption.dispatchEvent(new Event("change"));
  });
  recalculate();
}

function setupProfiles() {
  const source = document.getElementById("profile-data");
  if (!source) return;
  const profiles = JSON.parse(source.textContent);
  for (const fieldset of document.querySelectorAll("[data-party]")) {
    const { party: prefix, kind } = fieldset.dataset;
    fieldset.querySelector("[data-profile-select]").addEventListener("change", (event) => {
      const profile = profiles[kind][event.target.value];
      for (const input of fieldset.querySelectorAll(".grid input")) {
        const fallback = input.name.endsWith("country") ? "DE" : "";
        input.value = (profile && profile[input.name.slice(prefix.length)]) || fallback;
      }
      const vatGroup = fieldset.querySelector("[data-vat-group]");
      if (!vatGroup) return;
      vatGroup.checked = Boolean(profile && profile.vat_group);
      vatGroup.dispatchEvent(new Event("change"));
    });
  }
}

// The server drops a request that is too large together with all form values
function setupUploadLimit() {
  const form = document.querySelector("form[data-max-bytes]");
  if (!form) return;
  const message = document.getElementById("too-large");
  const inputs = [...form.querySelectorAll("input[type=file]")];
  const check = () => {
    const size = inputs.flatMap((input) => [...input.files]).reduce((sum, file) => sum + file.size, 0);
    message.hidden = size <= Number(form.dataset.maxBytes);
    return message.hidden;
  };
  for (const input of inputs) input.addEventListener("change", check);
  form.addEventListener("submit", (event) => {
    if (check()) return;
    event.preventDefault();
    message.scrollIntoView({ block: "center" });
  });
}

setupLines();
setupUploadLimit();
setupProfiles();
