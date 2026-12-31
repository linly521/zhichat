"use client";
import { useEffect, useRef } from "react";
import { Icon } from "./Icons";

export default function Modal({ title, children, onClose }: { title: string; children: React.ReactNode; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { const dialog = ref.current; dialog?.showModal(); return () => { dialog?.close(); }; }, []);
  return <dialog ref={ref} className="zc-modal" onCancel={onClose} aria-label={title} onClick={event => { if (event.target === event.currentTarget) { const r = event.currentTarget.getBoundingClientRect(); if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) onClose(); } }}><div className="zc-modal-header"><h2>{title}</h2><button className="zc-icon-button" onClick={onClose} aria-label="关闭窗口"><Icon name="close"/></button></div>{children}</dialog>;
}
