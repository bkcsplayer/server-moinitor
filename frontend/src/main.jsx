import React from "react";
import ReactDOM from "react-dom/client";
import { createHashRouter, Outlet, RouterProvider, useLocation } from "react-router-dom";
import Overview from "./Overview";
import Detail from "./Detail";
import "./styles.css";

function Shell() {
  const location = useLocation();
  const isDetail = location.pathname.startsWith("/server/");
  return (
    <div className={isDetail ? "app-shell detail-mode" : "app-shell"}>
      {!isDetail && (
        <div className="container">
          <Outlet />
        </div>
      )}
      {isDetail && <Outlet />}
    </div>
  );
}

const router = createHashRouter([
  {
    path: "/",
    element: <Shell />,
    children: [
      { index: true, element: <Overview /> },
      { path: "server/:id", element: <Detail /> },
    ],
  },
]);

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <RouterProvider router={router} />
  </React.StrictMode>,
);
