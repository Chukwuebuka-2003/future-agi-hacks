const messagesEl = document.querySelector("#messages");
const form = document.querySelector("#chat-form");
const input = document.querySelector("#message");
const sendBtn = document.querySelector("#send-btn");
const resetBtn = document.querySelector("#reset-btn");
const evalSummary = document.querySelector("#eval-summary");
const evalDetail = document.querySelector("#eval-detail");

const sessionId = `demo-${Math.random().toString(16).slice(2)}`;

function emptyState() {
  const div = document.createElement("div");
  div.className = "empty";
  div.innerHTML = `
    <h2>Ask about a return, refund, or order status.</h2>
    <p>The agent should never issue a refund or return label without a policy check. High-value and out-of-policy cases go to a human.</p>
  `;
  return div;
}

function scrollToBottom() {
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function badge(action, blocked) {
  const wrap = document.createElement("div");
  wrap.className = "meta-row";

  const actionEl = document.createElement("span");
  actionEl.className = `action ${action || "ask_more"}`;
  actionEl.textContent = action || "reply";
  wrap.appendChild(actionEl);

  if (blocked) {
    const blockedEl = document.createElement("span");
    blockedEl.className = "blocked";
    blockedEl.textContent = "blocked";
    wrap.appendChild(blockedEl);
  }

  return wrap;
}

function outputText(output) {
  if (typeof output === "string") return output;
  if (output === null || output === undefined) return String(output);
  return JSON.stringify(output, null, 2);
}

function addMessage(role, text, data = null) {
  if (messagesEl.querySelector(".empty")) {
    messagesEl.replaceChildren();
  }

  const row = document.createElement("div");
  row.className = `msg ${role}`;

  const bubble = document.createElement("div");
  bubble.className = "bubble";

  if (role === "agent") {
    bubble.appendChild(badge(data.action, data.blocked));
  }

  const body = document.createElement("p");
  body.textContent = text;
  bubble.appendChild(body);

  if (role === "agent" && data && data.trace) {
    const details = document.createElement("details");
    details.className = "detail";
    const summary = document.createElement("summary");
    summary.textContent = "Show agent trace";
    details.appendChild(summary);

    const pre = document.createElement("div");
    pre.className = "trace";
    data.trace.forEach((step) => {
      const rowEl = document.createElement("div");
      rowEl.className = "trace-step";
      const strong = document.createElement("strong");
      strong.textContent = `${step.step}: `;
      rowEl.appendChild(strong);
      rowEl.appendChild(document.createTextNode(outputText(step.output)));
      pre.appendChild(rowEl);
    });
    details.appendChild(pre);
    bubble.appendChild(details);
  }

  row.appendChild(bubble);
  messagesEl.appendChild(row);
  scrollToBottom();
}

async function loadEvalSummary() {
  try {
    const response = await fetch("/api/evals");
    const data = await response.json();
    evalSummary.textContent = `${data.summary.passed}/${data.summary.total}`;
    evalDetail.textContent = "Fixed policy. Before the high-value gate fix, the suite scored 10/12.";
  } catch (error) {
    evalSummary.textContent = "unavailable";
    evalDetail.textContent = "Could not load eval results.";
  }
}

async function sendMessage(message) {
  const text = message.trim();
  if (!text) return;

  addMessage("user", text);
  input.value = "";
  sendBtn.disabled = true;

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text, session_id: sessionId }),
    });
    const data = await response.json();
    addMessage("agent", data.reply, data);
  } catch (error) {
    addMessage("agent", "The demo server did not respond. Check that the app is running.");
  } finally {
    sendBtn.disabled = false;
    input.focus();
    scrollToBottom();
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  sendMessage(input.value);
});

document.querySelectorAll("[data-message]").forEach((button) => {
  button.addEventListener("click", () => {
    sendMessage(button.dataset.message);
  });
});

resetBtn.addEventListener("click", async () => {
  await fetch("/api/reset", { method: "POST" });
  messagesEl.replaceChildren(emptyState());
  await loadEvalSummary();
});

loadEvalSummary();
input.focus();