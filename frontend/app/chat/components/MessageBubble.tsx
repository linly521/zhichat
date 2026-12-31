import React from 'react';
import { Avatar, Collapse, Spin } from 'antd';
import { UserOutlined, RobotOutlined } from '@ant-design/icons';
import ReactMarkdown from 'react-markdown';
import { Message } from '../types/chat.types';


interface MessageBubbleProps {
  message: Message;
}

const MessageBubble: React.FC<MessageBubbleProps> = ({ message }) => {
  const { type, content, toolCall, status } = message;

  return (
    <div className={`mb-4 ${type === 'user' ? 'text-right flex justify-end' : 'text-left'}`}>
      <div className={`flex ${type === 'user' ? 'flex-row-reverse' : 'flex-row'} items-start gap-3 max-w-2xl`}>
        <Avatar
          size={40}
          className={`${type === 'user' ? 'bg-blue-500' : 'bg-gray-500'} text-white`}
        >
          {type === 'user' ? <UserOutlined /> : <RobotOutlined />}
        </Avatar>
        <div className={`p-3 rounded-lg ${type === 'user' ? 'bg-blue-50' : 'bg-gray-50'} flex-1`}>
          {type === 'ai' && status === 'streaming' && content === '' ? (
            toolCall ? <div><Spin size="small" /> 正在调用工具…</div> : <Spin size="small" />
          ) : (
            <> 
              {Array.isArray(toolCall?.calls) && (
                <Collapse defaultActiveKey={['0']} className="mt-2">
                  {toolCall!.calls.map((call, index: number) => (
                    <Collapse.Panel header={`工具 ${index + 1}：${call.name}`} key={index}>
                      <p className="mb-2">入参：{JSON.stringify(call.args)}</p>
                      {call.result && <p>结果：{call.result}</p>}
                    </Collapse.Panel>
                  ))}
                </Collapse>
              )}
              <ReactMarkdown>{content}</ReactMarkdown>
            </>
          )}
          {status === 'stopped' && <p className="mt-2 text-xs text-gray-500">已停止生成。</p>}
          {status === 'error' && <p className="mt-2 text-xs text-red-600">回复失败，请重试。</p>}
        </div>
      </div>
    </div>
  );
};

export default MessageBubble;
