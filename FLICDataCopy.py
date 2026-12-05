import os
import threading

class FLICDataCopy(object):
    CHUNK = 1024*1024
    SYNC_EVERY = 8*1024*1024

    def __init__(self, message, width=15, progressSymbol=u'▣ ', emptySymbol=u'□ '):
        self.width = width
 
        if self.width < 0:
            self.width = 0
 
        self.message = message
        self.progressSymbol = progressSymbol
        self.emptySymbol = emptySymbol
        self.isDataTransferring=False
        self.numFiles=0
        self.numCopied=0
        self.totalBytes=0
        self.bytesCopied=0
        self.copySuccess=False
        self.errorMessage=""
       
    def GetProgressString(self):
        # Progress is by bytes written to the USB, so large files don't leave the bar stuck,
        # and the megabytes shown keep moving so the screen doesn't look frozen.
        if(self.totalBytes<=0):
            progress=0
        else:
            progress = int(round( (self.bytesCopied / float(self.totalBytes)) * 100) )
        totalBlocks = self.width
        filledBlocks = int(round(progress / (100 / float(totalBlocks)) ))
        emptyBlocks = totalBlocks - filledBlocks

        progressBar = self.progressSymbol * filledBlocks + \
                      self.emptySymbol * emptyBlocks

        if not self.message:
            self.message = u''

        progressMessage = u'\r{0} {1}  {2}%  ({3:.0f} of {4:.0f} MB)'.format(self.message,
                                                    progressBar,
                                                    progress,
                                                    self.bytesCopied/1e6,
                                                    self.totalBytes/1e6)

        return progressMessage

    def countFiles(self,path):
        files = []         
        if os.path.isdir(path):          
            for path, dirs, filenames in os.walk(path):               
                files.extend(filenames)
 
        return len(files)
  
    def StartDataTransfer(self,src,target):
        self.targetPath=target
        self.sourcePath=src
        # Set before the thread starts so the caller's wait loop can't see False and stop early.
        self.isDataTransferring=True
        copyThread = threading.Thread(target=self.copyFilesWithProgress)        
        copyThread.start()    

    def countBytes(self,path):
        return sum(os.path.getsize(os.path.join(p, f)) for p, dirs, filenames in os.walk(path) for f in filenames)

    def copyFile(self,src,dest):
        # Contents only: copying permission bits fails on FAT-formatted sticks. Linux otherwise
        # holds writes in memory and the copy "finishes" long before the stick has the data;
        # syncing every few MB keeps the progress honest and leaves nothing for a long final sync.
        with open(src,'rb') as fsrc, open(dest,'wb') as fdst:
            unsynced=0
            while True:
                chunk=fsrc.read(self.CHUNK)
                if not chunk:
                    break
                fdst.write(chunk)
                unsynced+=len(chunk)
                if unsynced>=self.SYNC_EVERY:
                    fdst.flush()
                    os.fsync(fdst.fileno())
                    self.bytesCopied+=unsynced
                    unsynced=0
            fdst.flush()
            os.fsync(fdst.fileno())
            self.bytesCopied+=unsynced

    def makedirs(self,dest):
        if not os.path.exists(dest):
            os.makedirs(dest)   
    
    def copyFilesWithProgress(self):
        self.copySuccess=False
        self.errorMessage=""
        self.isDataTransferring=True
        try:           
            self.numFiles = self.countFiles(self.sourcePath)
            self.totalBytes = self.countBytes(self.sourcePath)
            self.bytesCopied = 0

            if self.numFiles > 0:
                self.makedirs(self.targetPath)

                self.numCopied = 0

                for path, dirs, filenames in os.walk(self.sourcePath):                                  
                    for directory in dirs:
                        destDir = path.replace(self.sourcePath,self.targetPath)
                        self.makedirs(os.path.join(destDir, directory))                    
                    for sfile in filenames:
                        srcFile = os.path.join(path, sfile)

                        destFile = os.path.join(path.replace(self.sourcePath, self.targetPath), sfile)                        
                        self.copyFile(srcFile, destFile)
                        self.numCopied += 1
                # Directory entries too, so the caller's unmount is quick and can't hang the screen.
                os.sync()

            self.isDataTransferring=False
            self.copySuccess=True
        except Exception as e:
            # e.g. "No space left on device" or "Read-only file system"; shown to the user.
            self.errorMessage=str(e)
            self.isDataTransferring=False
            self.copySuccess=False
        return
