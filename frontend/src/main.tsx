import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App, Unbuilt } from "./components/App";
import { readPayload } from "./data";
import "./styles.css";

const data = readPayload();
if (data?.title) document.title = data.title;
createRoot(document.getElementById("root")!).render(
  <StrictMode>{data && data.snapshots.length ? <App data={data} /> : <Unbuilt />}</StrictMode>,
);
