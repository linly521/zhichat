import React, { useRef } from "react";
import { Button, Input } from "antd";

interface MessageInputProps {
  input: string;
  setInput: (value: string) => void;
  handleSend: () => void;
  isStreaming: boolean;
  disabled?: boolean;
  onCancel: () => void;
}

const MessageInput: React.FC<MessageInputProps> = ({ input, setInput, handleSend, isStreaming, disabled, onCancel }) => {
  const composing = useRef(false);
  return (
    <div className="p-4 border-t">
      <div className="flex gap-2 items-center">
        <Input.TextArea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="请输入消息…"
          onKeyDown={(e) => {
            if (e.key !== "Enter") return;
            // Enter confirms a character while a Chinese/Japanese IME is composing.
            if (composing.current || e.nativeEvent.isComposing || e.keyCode === 229) return;
            if (e.ctrlKey) {
              e.preventDefault();
              if (disabled || isStreaming) return;
              const field = e.currentTarget;
              const start = field.selectionStart;
              const end = field.selectionEnd;
              setInput(input.slice(0, start) + "\n" + input.slice(end));
              requestAnimationFrame(() => field.setSelectionRange(start + 1, start + 1));
              return;
            }
            if (e.shiftKey || e.altKey || e.metaKey) return;
            e.preventDefault();
            if (!disabled && !isStreaming && input.trim()) handleSend();
          }}
          onCompositionStart={() => { composing.current = true; }}
          onCompositionEnd={() => { composing.current = false; }}
          disabled={disabled || isStreaming}
          aria-label="消息输入框"
          className="flex-1 min-h-[80px] p-3 rounded-lg border border-gray-300 focus:border-blue-500 focus:ring-blue-500 transition-colors"
          autoSize={{ minRows: 3, maxRows: 5 }}
        />
        <Button
          type="primary"
          className="bg-blue-500 hover:bg-blue-600 text-white h-24 px-6 rounded-lg transition-colors font-semibold shadow-md"
          onClick={isStreaming ? onCancel : handleSend}
          disabled={disabled || (!isStreaming && !input.trim())}
        >
          {isStreaming ? "停止" : "发送"}
        </Button>
      </div>
    </div>
  );
};

export default MessageInput;
