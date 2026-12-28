"use strict";

const el = (id) => document.getElementById(id);
const put = (id, value) => {
  el(id).textContent = value;
};
const money = (value) => "$" + value.toFixed(2);
const miles = (value) =>
  value.toLocaleString("en-US", { maximumFractionDigits: 1 });
const asLatLng = ([lng, lat]) => [lat, lng];
const form = el("form");
const { start, finish } = form.elements;
const params = new URLSearchParams(location.search);
let leafletBounds, activeRequest;

const map = L.map("map", { zoomControl: false, zoomSnap: 0.25 });
map.attributionControl.setPrefix(false);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution:
    '<a href="https://project-osrm.org/">OSRM</a> · <a href="https://www.geonames.org/">GeoNames</a> · <a href="https://leafletjs.com/">Leaflet</a> · <a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a>',
}).addTo(map);
L.control.zoom({ position: "topright" }).addTo(map);
const layers = L.layerGroup().addTo(map);

function fit(animate = true) {
  if (leafletBounds)
    map.fitBounds(leafletBounds, {
      padding: innerWidth <= 780 ? [38, 47] : [68, 66],
      maxZoom: 14,
      animate,
    });
}
map.on("resize", () => fit(false));
el("fit").onclick = () => {
  map.closePopup();
  fit(false);
};

function element(tag, text, cls = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = cls;
  return node;
}

function marker(position, label, title, content) {
  const node = element(
    "span",
    label,
    "location" + (typeof label === "number" ? "" : " endpoint"),
  );
  const icon = L.divIcon({
    className: "",
    html: node,
    iconSize: [36, 36],
    popupAnchor: [0, -15],
  });
  return L.marker(position, { title, alt: title, icon, riseOnHover: true })
    .addTo(layers)
    .bindPopup(content, { autoPanPadding: L.point(30, 45) });
}

function stopRow(s) {
  const city = s.city + ", " + s.state;
  const popup = element("div", "", "popup");
  const link = element("a", "View station on OpenStreetMap ↗");
  link.href = s.osm_url;
  link.target = "_blank";
  link.rel = "noopener";
  const unit = "$" + s.price_per_gallon.toFixed(3) + "/gal";
  popup.append(
    element("strong", city),
    element("div", s.name),
    element("div", s.address),
    element(
      "div",
      s.gallons.toFixed(2) + " gal × " + unit + " ≈ " + money(s.cost_usd),
    ),
    link,
  );
  const pin = marker(asLatLng(s.coordinates), s.number, city, popup);
  const row = element("button", "", "stop");
  const body = element("span", "", "station");
  body.append(
    element("b", city),
    element("small", s.name),
    element("small", unit + " · Mile " + miles(s.at_mile), "unit"),
  );
  const amount = element("span", money(s.cost_usd), "payment");
  amount.append(element("small", s.gallons.toFixed(2) + " gal"));
  row.append(element("span", s.number, "num"), body, amount);
  row.onclick = () => {
    map.setView(pin.getLatLng(), Math.max(map.getZoom(), 9), {
      animate: false,
    });
    pin.openPopup();
    if (innerWidth <= 780)
      el("map").scrollIntoView({ behavior: "smooth", block: "center" });
  };
  pin.on("popupopen", () => row.classList.add("active"));
  pin.on("popupclose", () => row.classList.remove("active"));
  el("stops").append(row);
}

function draw(data) {
  layers.clearLayers();
  const coords = data.geometry.coordinates.map(asLatLng);
  L.polyline(coords, { weight: 9, color: "#ffffff", opacity: 0.94 }).addTo(
    layers,
  );
  leafletBounds = L.polyline(coords, {
    weight: 5,
    color: "#047757",
    opacity: 1,
  })
    .addTo(layers)
    .getBounds();
  fit(false);
  for (const [xy, letter, name] of [
    [coords[0], "A", data.start],
    [coords.at(-1), "B", data.finish],
  ]) {
    const pin = marker(xy, letter, name, element("b", name));
    if (name.length < 24)
      pin.bindTooltip(element("b", name), {
        permanent: true,
        direction: "bottom",
        offset: [0, 21],
        className: "city-name",
        opacity: 1,
      });
  }
  put("cost", money(data.total_fuel_cost_usd));
  put("initial", money(data.departure_fuel.cost_usd));
  put("road", money(data.en_route_cost_usd));
  put("distance", miles(data.distance_miles) + " mi");
  put(
    "duration",
    Math.floor(data.driving_minutes / 60) +
      "h " +
      (data.driving_minutes % 60) +
      "m",
  );
  put("gallons", data.fuel_gallons.toFixed(1) + " gal");
  put("count", data.fuel_stops.length);
  el("stops").replaceChildren();
  data.fuel_stops.forEach(stopRow);
  if (!data.fuel_stops.length)
    el("stops").append(element("p", "Your departure fuel covers this trip."));
  const fuel = data.departure_fuel,
    quote = fuel.price_source;
  const reason = quote.station
    ? quote.station + " (" + quote.distance_miles + " mi from the start)"
    : "the national median because no matched pump is within 50 miles";
  put(
    "method",
    "Departure includes " +
      fuel.gallons.toFixed(2) +
      " gal at $" +
      fuel.price_per_gallon.toFixed(3) +
      "/gal, estimated from " +
      reason +
      ". The total includes departure fuel and all purchases along the way.",
  );
  el("result").hidden = false;
  el("copy").disabled = false;
}

async function submit(event) {
  event?.preventDefault();
  activeRequest?.abort();
  const controller = new AbortController();
  activeRequest = controller;
  const query = new URLSearchParams(new FormData(form));
  const url = "/api/route/?" + query;
  el("submit").disabled = true;
  el("copy").disabled = true;
  el("error").hidden = true;
  el("status").hidden = false;
  el("result").hidden = true;
  el("json").href = url;
  try {
    const response = await fetch(url, { signal: controller.signal });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error.message);
    history.replaceState(null, "", data.map_url);
    draw(data);
  } catch (error) {
    if (error.name === "AbortError") return;
    layers.clearLayers();
    leafletBounds = null;
    put(
      "error",
      error instanceof SyntaxError
        ? "Unable to load the trip. Please try again."
        : error.message,
    );
    if (!map.getZoom()) map.setView([39, -97], 4);
    el("error").hidden = false;
  } finally {
    if (activeRequest === controller) {
      el("submit").disabled = false;
      el("status").hidden = true;
    }
  }
}
form.onsubmit = submit;
el("swap").onclick = () => {
  [start.value, finish.value] = [finish.value, start.value];
};
el("copy").onclick = async () => {
  try {
    await navigator.clipboard.writeText(location.href);
    el("copy").lastElementChild.textContent = "Copied";
    setTimeout(
      () => (el("copy").lastElementChild.textContent = "Copy link"),
      1600,
    );
  } catch {
    window.prompt("Copy this trip link", location.href);
  }
};
for (const input of [start, finish]) {
  input.value = params.get(input.name) || input.value;
  let timer;
  input.oninput = () => {
    clearTimeout(timer);
    const value = input.value;
    input.list.replaceChildren();
    if (value.length < 2) return;
    timer = setTimeout(async () => {
      try {
        const response = await fetch(
          "/api/places/?q=" + encodeURIComponent(value),
        );
        const data = await response.json();
        if (input.value === value)
          input.list.replaceChildren(
            ...data.results.map((item) => new Option(item, item)),
          );
      } catch {
        /* The route form also accepts free text. */
      }
    }, 180);
  };
}
submit();
