// Cloudflare Pages Function: POST /api/feedback
// Keeps the recipient email 100% hidden server-side via Cloudflare Pages Environment Variables (Secrets).
// Supported providers (configure any ONE in Cloudflare Pages -> Settings -> Variables and Secrets):
//   1. WEB3FORMS_KEY (fastest, free, zero DNS setup — get key at https://web3forms.com/)
//   2. RESEND_API_KEY + FEEDBACK_TO_EMAIL (optional RESEND_FROM_EMAIL)
//   3. FORMSPREE_ENDPOINT (e.g. https://formspree.io/f/xxxxxxxx)

export async function onRequestPost(context) {
  const { request, env } = context;

  const jsonResp = (data, status = 200) =>
    new Response(JSON.stringify(data), {
      status,
      headers: {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
      },
    });

  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResp({ ok: false, error: "Invalid request payload." }, 400);
  }

  // Silent honeypot check for spam bots
  if (body && typeof body.website === "string" && body.website.trim() !== "") {
    return jsonResp({ ok: true });
  }

  const name = String(body?.name || "").trim().slice(0, 120);
  const contact = String(body?.contact || "").trim().slice(0, 160);
  const category = String(body?.category || "general").trim().slice(0, 40);
  const message = String(body?.message || "").trim().slice(0, 4000);
  const pageContext = String(body?.context || "").trim().slice(0, 240);

  if (!message || message.length < 2) {
    return jsonResp({ ok: false, error: "Please enter a message." }, 400);
  }

  const categoryLabels = {
    error: "Error / Bug Report (條文報錯)",
    suggestion: "Suggestion (功能建議)",
    general: "General Contact (一般聯絡)",
  };
  const catLabel = categoryLabels[category] || category;
  const subject = `[HK e-Legislation Reader] ${catLabel}${pageContext ? ` · ${pageContext}` : ""}`;
  const fullText = [
    `Category: ${catLabel}`,
    `Location: ${pageContext || "Index / Home"}`,
    `Name: ${name || "(Not provided)"}`,
    `Contact: ${contact || "(Not provided)"}`,
    "",
    "Message:",
    message,
  ].join("\n");

  try {
    // Provider 1: Web3Forms (zero DNS setup, recipient email bound to key on Web3Forms)
    if (env.WEB3FORMS_KEY) {
      const res = await fetch("https://api.web3forms.com/submit", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          access_key: env.WEB3FORMS_KEY,
          subject,
          from_name: name || "HK e-Legislation Reader User",
          message: fullText,
          replyto: contact.includes("@") ? contact : undefined,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.success) {
        return jsonResp({ ok: true });
      }
      return jsonResp({ ok: false, error: "Email relay failed. Please try again later." }, 502);
    }

    // Provider 2: Resend API
    if (env.RESEND_API_KEY && env.FEEDBACK_TO_EMAIL) {
      const res = await fetch("https://api.resend.com/emails", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${env.RESEND_API_KEY}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          from: env.RESEND_FROM_EMAIL || "HK e-Legislation Reader <onboarding@resend.dev>",
          to: [env.FEEDBACK_TO_EMAIL],
          subject,
          text: fullText,
          reply_to: contact.includes("@") ? contact : undefined,
        }),
      });
      if (res.ok) {
        return jsonResp({ ok: true });
      }
      return jsonResp({ ok: false, error: "Email delivery failed. Please try again later." }, 502);
    }

    // Provider 3: Formspree Endpoint
    if (env.FORMSPREE_ENDPOINT) {
      const res = await fetch(env.FORMSPREE_ENDPOINT, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          _subject: subject,
          name: name || "(Not provided)",
          contact: contact || "(Not provided)",
          category: catLabel,
          location: pageContext || "Index / Home",
          message,
        }),
      });
      if (res.ok) {
        return jsonResp({ ok: true });
      }
      return jsonResp({ ok: false, error: "Form relay failed. Please try again later." }, 502);
    }

    return jsonResp(
      { ok: false, error: "Feedback delivery is not yet configured on the server." },
      503
    );
  } catch {
    return jsonResp({ ok: false, error: "Network error while sending feedback." }, 502);
  }
}
