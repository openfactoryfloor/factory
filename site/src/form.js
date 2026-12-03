// The "register your interest" form on openfactoryfloor.com. It sends what is typed, as JSON, to the address the
// form names (data-endpoint, written when the site is built), and says in the page what came of it. Nothing typed
// is put in the page's address, kept in the browser, or sent anywhere else. hosting/contact/handler.py receives it.
(function () {
  "use strict";
  var form = document.getElementById("interest");
  if (!form) return;
  var endpoint = form.getAttribute("data-endpoint");
  var said = document.getElementById("said");
  var button = form.querySelector("button[type=submit]");
  var opened = Date.now();
  var script = document.getElementById("needs-script");
  if (script) script.hidden = true;
  if (!endpoint || !button) return;
  button.disabled = false;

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
      seconds: Math.round((Date.now() - opened) / 1000)
    };
    button.disabled = true;
    said.className = "said";
    said.textContent = "";
    fetch(endpoint, {
      method: "POST",
      mode: "cors",
      credentials: "omit",
      cache: "no-store",
      referrerPolicy: "no-referrer",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body)
    }).then(function (answer) {
      return answer.json().catch(function () { return {}; }).then(function (data) { return {ok: answer.ok, data: data}; });
    }).then(function (result) {
      if (result.ok) {
        form.reset();
        say("Thank you. We have your note, and will write when hosted floors are ready.", true);
      } else {
        var why = result.data && typeof result.data.error === "string" ? result.data.error : "It could not be sent.";
        say(why + " Nothing was kept. Please check it and try again.", false);
        button.disabled = false;
      }
    }).catch(function () {
      say("It could not be sent: the connection failed. Nothing was kept. Please try again in a moment.", false);
      button.disabled = false;
    });
  });
})();
