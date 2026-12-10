const layer = document.querySelector("#component-layer");
const status = document.querySelector("#release-status");
const table = document.querySelector("#component-rows");
let components = [];
let update;

async function install(component, button) {
  if (!window.confirm(`Install ${component.label} ${component.latest} on this server?`)) return;
  const operator = component.operator_required ? window.prompt("Enter the local update operator code") : undefined;
  if (component.operator_required && !operator) return;
  button.disabled = true;
  try {
    const response = await fetch("/api/stack-update", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({id: component.id, version: component.latest, operator}),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "The update could not start.");
    update = result;
    await refresh();
  } catch (error) {
    status.textContent = error.message;
    button.disabled = false;
  }
}

function cell(row, value, name = "td") {
  const node = document.createElement(name);
  node.textContent = value || "—";
  row.append(node);
  return node;
}

function draw() {
  const rows = [];
  for (const component of components) {
    if (layer.value && component.layer !== layer.value) continue;
    const row = document.createElement("tr");
    const name = cell(row, component.label, "th");
    name.scope = "row";
    const type = document.createElement("small");
    type.textContent = component.layer;
    name.append(type);
    cell(row, component.installed);
    cell(row, component.latest);
    cell(row, component.status);
    const actions = document.createElement("td");
    if (component.update_available) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "Update";
      button.disabled = ["downloading", "installing"].includes(update?.status);
      button.addEventListener("click", () => install(component, button));
      actions.append(button, " ");
    }
    if (component.source && /^https:\/\/github\.com\//.test(component.source)) {
      const link = document.createElement("a");
      link.href = component.source;
      link.textContent = "Release notes";
      link.target = "_blank";
      link.rel = "noopener";
      actions.append(link);
    }
    row.append(actions);
    rows.push(row);
  }
  table.replaceChildren(...rows);
}

async function refresh() {
  try {
    const response = await fetch("/api/stack-versions", {cache: "no-store"});
    if (!response.ok) throw new Error();
    const result = await response.json();
    components = result.components;
    update = result.update;
    const current = layer.value;
    layer.replaceChildren(new Option("All components", ""), ...[...new Set(components.map(item => item.layer))]
      .sort().map(name => new Option(name, name)));
    if ([...layer.options].some(option => option.value === current)) layer.value = current;
    const checked = result.checked_at ? `Last release check ${new Date(result.checked_at).toLocaleString()}` : "";
    status.textContent = update?.message || (result.checking ? "Checking release channels…" : checked || "Waiting for the first release check");
    draw();
    if (result.checking || ["downloading", "installing"].includes(update?.status)) setTimeout(refresh, 5000);
  } catch {
    status.textContent = "Versions are temporarily unavailable.";
  }
}

layer.addEventListener("change", draw);
refresh();
