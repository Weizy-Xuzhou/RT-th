// 导入 express 和 cors 模块
const express = require('express');
const cors = require('cors');
const fs = require('fs'); // 添加文件系统模块
const path = require('path'); // 添加路径模块
// const http = require('http'); // 添加HTTP模块用于发送请求
const multer = require('multer');


const app = express();
const PORT = 3000;


// 使用 CORS 中间件（允许跨域请求）
app.use(cors());

// 设置静态文件目录（存放前端页面）
app.use(express.static('public'));
app.use('/localimages',express.static('public/images')); // 存放本地图片
app.use('/localimages1',express.static('public/uploads')); // 存放本地图片

 // 确保数据存储目录存在
 const dataDir = path.join(__dirname, 'data');
 if (!fs.existsSync(dataDir)) {
   fs.mkdirSync(dataDir);
 }

// 如果上传目录不存在，则创建
const UPLOAD_FOLDER = path.join(__dirname, 'public', 'uploads');
if (!fs.existsSync(UPLOAD_FOLDER)) {
  fs.mkdirSync(UPLOAD_FOLDER, { recursive: true });
}

const storage = multer.diskStorage({
  destination: function (req, file, cb) {
    cb(null, UPLOAD_FOLDER);
  },
  filename: function (req, file, cb) {
      cb(null, file.originalname); // 文件按原名保存 
  }
});

const upload = multer({ storage: storage });

// 定义根路由
app.get('/', (req, res) => {
  res.send(`
    <!DOCTYPE html>
    <html lang="zh-CN">
    <head>
      <meta charset="UTF-8">
      <meta name="viewport" content="width=device-width, initial-scale=1.0">
      <title>图像识别系统</title>
      <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
      <style>
        * {
          margin: 0;
          padding: 0;
          box-sizing: border-box;
        }
        
        body {
          font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
          background: linear-gradient(135deg, #1a2a6c, #2c3e50, #4a69bd);
          margin: 0;
          padding: 20px;
          min-height: 100vh;
          color: #fff;
          display: flex;
          justify-content: center;
          align-items: center;
        }
        
        .container {
          max-width: 900px;
          width: 100%;
          padding: 20px;
        }
        
        .header {
          text-align: center;
          margin-bottom: 40px;
        }
        
        .logo {
          font-size: 4rem;
          margin-bottom: 20px;
          color: #00c9ff;
          text-shadow: 0 0 15px rgba(0, 201, 255, 0.5);
        }
        
        h1 {
          font-size: 2.8rem;
          margin-bottom: 10px;
          background: linear-gradient(to right, #00c9ff, #92fe9d);
          -webkit-background-clip: text;
          -webkit-text-fill-color: transparent;
          text-shadow: 0 2px 4px rgba(0,0,0,0.3);
        }
        
        .subtitle {
          font-size: 1.4rem;
          opacity: 0.9;
          color: #e0e0e0;
          margin-bottom: 30px;
        }
        
        .dashboard {
          background: rgba(255, 255, 255, 0.1);
          backdrop-filter: blur(10px);
          border-radius: 20px;
          padding: 30px;
          box-shadow: 0 15px 35px rgba(0,0,0,0.3);
          border: 1px solid rgba(255,255,255,0.1);
        }
        
        .system-status {
          display: flex;
          justify-content: space-between;
          margin-bottom: 30px;
          padding: 20px;
          background: rgba(0, 0, 0, 0.2);
          border-radius: 15px;
        }
        
        .status-card {
          text-align: center;
          padding: 20px;
          flex: 1;
        }
        
        .status-icon {
          font-size: 3rem;
          margin-bottom: 15px;
          color: #2ecc71;
        }
        
        .status-value {
          font-size: 1.8rem;
          font-weight: bold;
          margin-bottom: 5px;
        }
        
        .status-label {
          font-size: 1.1rem;
          color: #bdc3c7;
        }
        
        .api-endpoints {
          margin-bottom: 30px;
        }
        
        .section-title {
          font-size: 1.8rem;
          margin-bottom: 20px;
          color: #00c9ff;
          display: flex;
          align-items: center;
          gap: 10px;
        }
        
        .section-title i {
          font-size: 2rem;
        }
        
        .endpoints-grid {
          display: grid;
          grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
          gap: 20px;
        }
        
        .endpoint-card {
          background: rgba(44, 62, 80, 0.7);
          border-radius: 15px;
          padding: 25px;
          transition: all 0.3s ease;
          border-left: 4px solid #3498db;
        }
        
        .endpoint-card:hover {
          transform: translateY(-5px);
          background: rgba(44, 62, 80, 0.9);
          box-shadow: 0 10px 25px rgba(0,0,0,0.3);
        }
        
        .endpoint-card h3 {
          font-size: 1.5rem;
          margin-bottom: 15px;
          display: flex;
          align-items: center;
          gap: 10px;
        }
        
        .endpoint-card h3 i {
          color: #3498db;
        }
        
        .endpoint-info {
          margin-bottom: 15px;
          padding: 12px;
          background: rgba(0, 0, 0, 0.3);
          border-radius: 8px;
          font-family: monospace;
        }
        
        .endpoint-desc {
          color: #ecf0f1;
          margin-bottom: 10px;
          line-height: 1.6;
        }
        
        .storage-info {
          padding: 25px;
          background: rgba(0, 0, 0, 0.2);
          border-radius: 15px;
          margin-top: 30px;
        }
        
        .btn-container {
          text-align: center;
          margin-top: 30px;
        }
        
        .btn {
          display: inline-block;
          background: linear-gradient(to right, #00c9ff, #92fe9d);
          color: #2c3e50;
          text-decoration: none;
          padding: 15px 40px;
          border-radius: 50px;
          font-size: 1.3rem;
          font-weight: bold;
          transition: all 0.3s ease;
          box-shadow: 0 5px 15px rgba(0,0,0,0.3);
          border: none;
          cursor: pointer;
          display: flex;
          align-items: center;
          justify-content: center;
          gap: 10px;
          margin: 0 auto;
        }
        
        .btn:hover {
          transform: translateY(-5px);
          box-shadow: 0 10px 20px rgba(0,0,0,0.4);
        }
        
        .footer {
          text-align: center;
          margin-top: 40px;
          padding-top: 20px;
          border-top: 1px solid rgba(255,255,255,0.1);
          color: #bdc3c7;
          font-size: 0.9rem;
        }
        
        @media (max-width: 768px) {
          .system-status {
            flex-direction: column;
            gap: 20px;
          }
          
          h1 {
            font-size: 2.2rem;
          }
          
          .subtitle {
            font-size: 1.2rem;
          }
        }
      </style>
    </head>
    <body>
      <div class="container">
        <div class="header">
          <div class="logo">
            <i class="fas fa-eye"></i>
          </div>
          <h1>图像识别系统</h1>
          <p class="subtitle">智能图像分析与识别平台</p>
        </div>
        
        <div class="dashboard">
          <div class="system-status">
            <div class="status-card">
              <div class="status-icon">
                <i class="fas fa-server"></i>
              </div>
              <div class="status-value">在线</div>
              <div class="status-label">服务器状态</div>
            </div>
            
            <div class="status-card">
              <div class="status-icon">
                <i class="fas fa-bolt"></i>
              </div>
              <div class="status-value">${PORT}</div>
              <div class="status-label">服务端口</div>
            </div>
            
            <div class="status-card">
              <div class="status-icon">
                <i class="fas fa-database"></i>
              </div>
              <div class="status-value">50</div>
              <div class="status-label">最大存储记录</div>
            </div>
          </div>
          
          <div class="api-endpoints">
            <h2 class="section-title">
              <i class="fas fa-plug"></i> API 端点
            </h2>
            
            <div class="endpoints-grid">
              <div class="endpoint-card">
                <h3><i class="fas fa-camera"></i> 图像识别数据</h3>
                <div class="endpoint-info">GET /api/data/user</div>
                <p class="endpoint-desc">获取最新的图像识别结果，包括识别标签、置信度和处理时间等信息。</p>
              </div>
              
              <div class="endpoint-card">
                <h3><i class="fas fa-history"></i> 历史识别数据</h3>
                <div class="endpoint-info">GET /api/history/daily</div>
                <p class="endpoint-desc">获取所有保存的图像识别历史记录，按时间倒序排列。</p>
              </div>
              
              <div class="endpoint-card">
                <h3><i class="fas fa-cloud-upload-alt"></i> 图像处理接口</h3>
                <div class="endpoint-info">POST /api/processed</div>
                <p class="endpoint-desc">接收图像处理结果并保存到系统数据库中。</p>
              </div>
              
              <div class="endpoint-card">
                <h3><i class="fas fa-file-code"></i> 前端页面</h3>
                <div class="endpoint-info">GET /tuxiangshibie_v1.html</div>
                <p class="endpoint-desc">访问图像识别系统的前端展示界面。</p>
              </div>
            </div>
          </div>
          
          <div class="storage-info">
            <h2 class="section-title">
              <i class="fas fa-hdd"></i> 数据存储说明
            </h2>
            <p>所有获取的图像识别数据存储在本地文件中，路径为项目目录下的 <code>data</code> 文件夹。</p>
            <p>每次新的识别结果都会添加到文件中，系统最多保留最近50条记录。</p>
            <p>历史数据文件: <code>image_data.json</code></p>
          </div>
          
          <div class="btn-container">
            <a href="tuxiangshibie.html" class="btn">
              <i class="fas fa-external-link-alt"></i> 访问图像识别系统
            </a>
          </div>
        </div>
        
        <div class="footer">
          <p>图像识别系统 &copy; ${new Date().getFullYear()} | 服务器版本 1.2.0</p>
          <p>系统运行中 | 最后更新: ${new Date().toLocaleString()}</p>
        </div>
      </div>
    </body>
    </html>
  `);
});


// 前端获取图像识别数据
app.get('/api/data/user', (req, res) => {
  try {
    const filePath = path.join(dataDir, 'image_data.json');
    
    // 检查文件是否存在
    if (!fs.existsSync(filePath)) {
      return res.json({
        status: 'success',
        message: '历史数据文件不存在',
        data: null  // 返回null而不是空数组
      });
    }
    
    // 读取文件内容
    const fileContent = fs.readFileSync(filePath, 'utf8');
    const historyData = JSON.parse(fileContent);
    
    // 只返回第一个记录
    const firstRecord = historyData.length > 0 ? historyData[0] : null;
    
    res.json({
      status: 'success',
      message: '图像识别数据获取成功',
      data: firstRecord  // 只返回第一个记录
    });
    
  } catch (error) {
    console.error('获取数据时出错:', error);
    res.status(500).json({
      status: 'error',
      message: '无法获取图像识别数据',
      error: error.message
    });
  }
});


// 接收板端文件
app.post('/api/localprocessed', upload.fields([
  { name: 'file', maxCount: 1 },
  { name: 'meta', maxCount: 1 }
]), (req, res) => {

  try {
    // 获取上传的文件
    const imageFile = req.files['file'] ? req.files['file'][0] : null;
    const metaFile = req.files['meta'] ? req.files['meta'][0] : null;

    if (!imageFile || !metaFile) {
      return res.status(400).send('缺少必要的文件');
    }

    // 解析文本文件内容
    let metaData;
    try {
      const metaContent = fs.readFileSync(metaFile.path, 'utf8');
      metaData = JSON.parse(metaContent);
    } catch (error) {
      console.error('解析meta文件出错:', error);
      return res.status(400).send('meta文件格式错误');
    }

    // 构建图片URL
    const baseUrl = `http://192.168.1.135:3000`;
    const imageUrl = `${baseUrl}/localimages1/${imageFile.filename}`;

    // 构建新数据对象
    const newData = {
      confidence: metaData.confidence,
      tag: metaData.tag,
      image: imageUrl,
      source: metaData.source,
      boundingBoxes:metaData.boundingBoxes,
      timestamp: new Date().toISOString()
    };

    // 保存到JSON文件
    saveDataToFile('image_data.json', newData);

    res.send({
      message: '数据保存成功',
      data: newData
    });
  } catch (error) {
    console.error('处理上传时出错:', error);
    res.status(500).send('服务器错误');
  }
});


// 前端获取图像处理历史数据
app.get('/api/history/daily', (req, res) => {
  try {
    const filePath = path.join(dataDir, 'image_data.json');
    
    // 检查文件是否存在
    if (!fs.existsSync(filePath)) {
      return res.json({
        status: 'success',
        message: '历史数据文件不存在',
        data: []
      });
    }
    
    // 读取文件内容
    const fileContent = fs.readFileSync(filePath, 'utf8');
    const historyData = JSON.parse(fileContent);
    
    res.json({
      status: 'success',
      message: '图像识别历史数据获取成功',
      data: historyData
    });
    
  } catch (error) {
    console.error('获取历史数据时出错:', error);
    res.status(500).json({
      status: 'error',
      message: '无法获取图像识别历史数据',
      error: error.message
    });
  }
});

// 启动服务器
app.listen(PORT, () => {
  console.log(`服务器运行在 http://localhost:${PORT}`);
  console.log(`数据存储目录: ${dataDir}`);
  console.log('可用API端点:');
  console.log('  GET /api/data/user          - 获取图像识别数据');
  console.log('  GET /api/history/daily      - 获取图像识别历史数据');
});

// 辅助函数：将数据保存到文件（最多保留5000条记录）
function saveDataToFile(filename, newData) {
  try {
    const filePath = path.join(dataDir, filename);
    let dataArray = [];
    
    // 如果文件已存在，读取现有数据
    if (fs.existsSync(filePath)) {
      const fileContent = fs.readFileSync(filePath, 'utf8');
      try {
        dataArray = JSON.parse(fileContent);
      } catch (e) {
        console.error(`解析文件 ${filename} 时出错:`, e);
      }
    }
    
    // 添加新数据到数组开头
    dataArray.unshift(newData);
    
    // 限制最多保存5000条记录
    if (dataArray.length > 5000) {
      dataArray = dataArray.slice(0, 5000);
    }
    
    // 保存回文件
    fs.writeFileSync(filePath, JSON.stringify(dataArray, null, 2));
    console.log(`数据已保存到: ${filePath}`);
  } catch (error) {
    console.error(`保存数据到文件 ${filename} 时出错:`, error);
  }
}
