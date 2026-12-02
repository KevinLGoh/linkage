import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import favicon from "./assets/favicon.svg";
import { App, Unbuilt } from "./components/App";
import { readPayload } from "./data";
import "./styles.css";

const data = readPayload();
if (data?.title) document.title = data.title;
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {/* Rendered here, because the build only inlines assets that the code imports. */}
    <link rel="icon" href={favicon} type="image/svg+xml" />
    {data && data.snapshots.length ? <App data={data} /> : <Unbuilt />}
  </StrictMode>,
);
