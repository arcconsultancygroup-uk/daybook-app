/* Generic ordered node editor. The host supplies node types, labels and choices.
   Reads/writes a nodes array. Connectors represent one directed path. */
class NodePathEditor extends HTMLElement {
  #nodes = [];
  #types = {};
  #drag = null;

  configure(types, nodes) {
    this.#types = types;
    this.#nodes = nodes.map(node => ({...node}));
    this.#render();
  }

  get nodes() { return this.#nodes.map(node => ({...node})); }

  #move(from, to) {
    if (from === to || to < 0 || to >= this.#nodes.length || !this.#types[this.#nodes[from].type].removable ||
        !this.#types[this.#nodes[to].type].removable) return;
    const [node] = this.#nodes.splice(from, 1);
    this.#nodes.splice(to, 0, node);
    this.#render();
    this.querySelectorAll(".path-edit-node")[to].querySelector("input,select").focus();
  }

  #render() {
    const el = (tag, content, className) => {
      const node = document.createElement(tag);
      if (content) node.textContent = content;
      if (className) node.className = className;
      return node;
    };
    const button = (text, label, action) => {
      const node = el("button", text, "chip");
      node.type = "button";
      node.setAttribute("aria-label", label);
      node.onclick = action;
      return node;
    };
    const path = el("ol", "", "path-edit-list");
    path.setAttribute("role","list");
    path.setAttribute("aria-label","Editable payment path");
    this.#nodes.forEach((node, index) => {
      const type = this.#types[node.type];
      const row = el("li", "", "path-edit-node");
      const label = el("label", type.label, "field");
      const control = el(type.options ? "select" : "input");
      if (type.options) {
        const placeholder = new Option("Choose " + type.label.toLowerCase(), "");
        control.add(placeholder);
        type.options.forEach(({value, label}) => control.add(new Option(label, value)));
      } else control.maxLength = type.maxLength || 100;
      control.required = true;
      control.value = node.value;
      control.oninput = () => { node.value = control.value; };
      label.append(control);
      row.append(label);
      if (type.removable) {
        const tools = el("div", "", "routing-actions path-node-actions");
        const earlier = button("↑", "Move node " + (index + 1) + " earlier", () => this.#move(index, index - 1));
        earlier.disabled = !this.#types[this.#nodes[index - 1]?.type]?.removable;
        const later = button("↓", "Move node " + (index + 1) + " later", () => this.#move(index, index + 1));
        later.disabled = !this.#types[this.#nodes[index + 1]?.type]?.removable;
        const remove = button("Remove", "Remove node " + (index + 1), () => {
          this.#nodes.splice(index, 1);
          this.#render();
          this.querySelector("input,select").focus();
        });
        remove.disabled = this.#nodes.filter(n => n.type === node.type).length <= (type.minimum || 0);
        const handle = el("span", "⠿", "path-drag");
        handle.title = "Drag to rearrange";
        handle.draggable = true;
        handle.setAttribute("aria-hidden","true");
        handle.ondragstart = event => { this.#drag = index; event.dataTransfer.setData("text/plain", "node"); };
        handle.ondragend = () => { this.#drag = null; };
        row.ondragover = event => { if (this.#drag !== null) event.preventDefault(); };
        row.ondrop = event => {
          if (this.#drag === null) return;
          event.preventDefault();
          this.#move(this.#drag, index);
          this.#drag = null;
        };
        tools.append(handle, earlier, later, remove);
        row.append(tools);
      }
      path.append(row);
    });
    this.replaceChildren(path);
    for (const [type, descriptor] of Object.entries(this.#types)) {
      if (!descriptor.removable) continue;
      const add = button("Add " + descriptor.label.toLowerCase() + " node", "Add " + descriptor.label.toLowerCase() + " node", () => {
        this.#nodes.push({type,value:""});
        this.#render();
        this.querySelector(".path-edit-node:last-child select, .path-edit-node:last-child input")?.focus();
      });
      add.disabled = this.#nodes.filter(node => node.type === type).length >= (descriptor.maximum || 8);
      this.append(add);
    }
  }
}
customElements.define("node-path-editor", NodePathEditor);
