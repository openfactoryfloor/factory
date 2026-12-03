// The "register your interest" form on openfactoryfloor.com. It sends what is typed, as JSON, to this same site
// (/api/contact, which CloudFront passes to hosting/contact/handler.py), and says in the page what came of it.
// Nothing typed is put in the page's address, kept in the browser, or sent anywhere else.
(function () {
  "use strict";
  var form = document.getElementById("interest");
  if (!form) return;
  var said = document.getElementById("said");
  var button = form.querySelector("button[type=submit]");
  var opened = Date.now();
  var note = document.getElementById("needs-script");
  if (note) note.hidden = true;
  if (!button || !said) return;
  button.disabled = false;
  var failed = "Your message could not be sent, and it was not kept. Please try again later.";

  function say(words, ok) {
    said.textContent = words;
    said.className = "said " + (ok ? "ok" : "no");
    said.focus();
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (!form.reportValidity()) return;
    var field = function (name) { var el = form.elements[name]; return el ? el.value : ""; };
    var body = {
      name: field("name").trim(),
      email: field("email").trim(),
      organisation: field("organisation").trim(),
      message: field("message").trim(),
      website: field("website"),
      elapsed: Date.now() - opened
    };
    button.disabled = true;
    said.className = "said";
    said.textContent = "";
    fetch("/api/contact", {
      method: "POST",
      credentials: "omit",
      cache: "no-store",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body)
    }).then(function (answer) {
      return answer.json().catch(function () { return {}; }).then(function (data) { return {ok: answer.ok, data: data}; });
    }).then(function (result) {
      if (result.ok && result.data && result.data.ok === true) {
        form.reset();
        say("Thank you. Your message was sent, and we will write when hosted floors are ready.", true);
      } else {
        var why = result.data && typeof result.data.error === "string" && result.data.error.length < 200 ? result.data.error : "";
        say(why ? "Your message could not be sent, and it was not kept: " + why : failed, false);
        button.disabled = false;
      }
    }).catch(function () {
      say(failed, false);
      button.disabled = false;
    });
  });
})();
