const chatMessages = document.getElementById("chatMessages");
const transcriptInput = document.getElementById("transcriptInput");
const syncStatus = document.getElementById("syncStatus");
const micBtn = document.getElementById("micBtn");
const uploadBtn = document.getElementById("uploadBtn");
const sendBtn = document.getElementById("sendBtn");
const pdfInput = document.getElementById("pdfInput");

function addMessage(role, speaker, text) {
  const item = document.createElement("article");
  item.className = `msg ${role}`;
  item.innerHTML = `<span class="who">${speaker}</span>${text}`;
  chatMessages.appendChild(item);
  chatMessages.scrollTop = chatMessages.scrollHeight;
}

function setStatus(text, live = false) {
  syncStatus.textContent = text;
  syncStatus.classList.toggle("live", live);
}

function renderConversation(messages, aiMessage) {
  chatMessages.innerHTML = "";
  messages.forEach((m) => {
    const speaker = m.role === "rep" ? "Rep" : "Customer";
    addMessage(m.role, speaker, m.text);
  });
  addMessage("ai", "AI", aiMessage || "Got it. I have registered this in your Airtable base.");
}

async function processTranscript(transcript) {
  if (!transcript.trim()) {
    alert("Please provide conversation text first.");
    return;
  }

  setStatus("Processing...", true);
  try {
    const res = await fetch("/api/process-chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ transcript }),
    });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error || "Failed to process");

    renderConversation(data.messages || [], data.ai_message);
    setStatus(data.crm?.mode === "airtable" ? "Synced to Airtable" : "Not synced", data.crm?.mode === "airtable");
  } catch (err) {
    addMessage("ai", "AI", `I could not update Airtable: ${err.message}`);
    setStatus("Sync failed", false);
  }
}

sendBtn.addEventListener("click", () => processTranscript(transcriptInput.value));

uploadBtn.addEventListener("click", () => pdfInput.click());
pdfInput.addEventListener("change", async () => {
  if (!pdfInput.files?.length) return;
  const form = new FormData();
  form.append("file", pdfInput.files[0]);

  setStatus("Reading PDF...", true);
  try {
    const res = await fetch("/api/upload-pdf", {
      method: "POST",
      body: form,
    });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error || "PDF processing failed");

    transcriptInput.value = data.transcript || "";
    renderConversation(data.messages || [], data.ai_message);
    setStatus(data.crm?.mode === "airtable" ? "Synced to Airtable" : "Not synced", data.crm?.mode === "airtable");
  } catch (err) {
    addMessage("ai", "AI", `I could not process that PDF: ${err.message}`);
    setStatus("PDF failed", false);
  } finally {
    pdfInput.value = "";
  }
});

let recognition;
if (window.SpeechRecognition || window.webkitSpeechRecognition) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  recognition = new SR();
  recognition.continuous = false;
  recognition.interimResults = false;
  recognition.lang = "en-US";

  recognition.onstart = () => setStatus("Listening...", true);
  recognition.onresult = (event) => {
    const text = event.results?.[0]?.[0]?.transcript || "";
    transcriptInput.value = (transcriptInput.value + " " + text).trim();
    setStatus("Voice captured", true);
  };
  recognition.onerror = () => setStatus("Mic error", false);
  recognition.onend = () => {
    if (!syncStatus.textContent.includes("Synced")) setStatus("Ready", false);
  };

  micBtn.addEventListener("click", () => recognition.start());
} else {
  micBtn.disabled = true;
  micBtn.textContent = "No Mic";
}

addMessage("ai", "AI", "Share a transcript, upload a PDF, or tap Speak. I will capture it and register name/company in Airtable.");
setStatus("Ready", false);
